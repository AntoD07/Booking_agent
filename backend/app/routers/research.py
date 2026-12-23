import logging
from datetime import datetime, timezone

import anthropic
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import enrichment
from app.config import anthropic_api_key
from app.db import SessionLocal, get_db
from app.models import Band, ResearchRun, Venue, VenueStatus
from app.schemas import ResearchRunOut, ResearchStartIn, StaleDatesReset
from app.security import current_band
from app.voice import load_voice

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/research", tags=["research"])


def _api_key_for(band: Band) -> str | None:
    """The band's own key when it has one, otherwise the shared env key."""
    return band.anthropic_api_key or anthropic_api_key()


def _require_api_key(band: Band) -> None:
    if not _api_key_for(band):
        raise HTTPException(
            status_code=503, detail="ANTHROPIC_API_KEY is not configured"
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fail_stale_runs(db: Session) -> None:
    """A run left "running" by a restart must not lock the button forever."""
    cutoff = _now() - enrichment.STALE_RUN_AFTER
    changed = False
    for run in db.scalars(select(ResearchRun).where(ResearchRun.status == "running")):
        started = run.started_at
        if started.tzinfo is None:  # SQLite drops tzinfo
            started = started.replace(tzinfo=timezone.utc)
        if started < cutoff:
            run.status = "failed"
            run.error = "The search was interrupted (server restarted)."
            run.note = None
            run.finished_at = _now()
            changed = True
    if changed:
        db.commit()


def fail_running_runs() -> None:
    """At startup, fail every still-"running" run: a restart killed any job
    that was in flight, so it can never finish and must not stay "running"."""
    with SessionLocal() as db:
        stuck = list(
            db.scalars(select(ResearchRun).where(ResearchRun.status == "running"))
        )
        for run in stuck:
            run.status = "failed"
            run.error = "The search was interrupted (server restarted)."
            run.note = None
            run.finished_at = _now()
        if stuck:
            db.commit()
            logger.info("failed %d orphaned research run(s) at startup", len(stuck))


def _note(run_id: int, message: str) -> None:
    """Progress update in its own short-lived session, so the multi-minute
    Claude call never holds a DB connection open — serverless Postgres drops
    idle ones, and the later completion commit would then fail."""
    with SessionLocal() as db:
        run = db.get(ResearchRun, run_id)
        if run is not None and run.status == "running":
            run.note = message[:300]
            db.commit()


def _mark_failed(run_id: int, error: str) -> None:
    with SessionLocal() as db:
        run = db.get(ResearchRun, run_id)
        if run is not None:
            run.status = "failed"
            run.error = error
            run.note = None
            run.finished_at = _now()
            db.commit()


def _run_research(
    run_id: int, band_id: int, api_key: str | None, venue_id: int | None = None
) -> None:
    """Background job: research a batch of the band's venues and record it.

    Every database touch uses its own short-lived session, so no connection is
    held across the long Claude call. Holding one caused the run to strand as
    "running": the connection was dropped mid-run and the completion commit
    then failed on it.
    """
    try:
        # 1. Pick the venues and build the payload (short session).
        with SessionLocal() as db:
            run = db.get(ResearchRun, run_id)
            if run is None:
                return
            if venue_id is not None:
                # An explicit per-card request researches that venue, full
                # stop — no cooldown, even if nothing looks missing.
                venue = db.scalar(
                    select(Venue).where(
                        Venue.band_id == band_id, Venue.id == venue_id
                    )
                )
                venues = [venue] if venue is not None else []
            else:
                venues = enrichment.select_venues(db, band_id)
            if not venues:
                run.status = "completed"
                run.summary = (
                    "Every venue is either complete or was researched in the "
                    "last two weeks — nothing to do."
                )
                run.note = None
                run.finished_at = _now()
                db.commit()
                return
            payload = [
                enrichment._venue_payload(v, enrichment.missing_fields(v))
                for v in venues
            ]
            venue_ids = [v.id for v in venues]
            reference_artists = enrichment.reference_artist_names(db, band_id)
            voice = load_voice(db, band_id)

        _note(run_id, f"Researching {len(payload)} venues…")

        # 2. The long Claude call — no DB connection held across it.
        findings = enrichment.research_batch(
            payload,
            progress=lambda message: _note(run_id, message),
            api_key=api_key,
            reference_artists=reference_artists,
            voice=voice,
        )

        # 3. Apply findings and finish (fresh session, fresh connection).
        with SessionLocal() as db:
            run = db.get(ResearchRun, run_id)
            if run is None:
                return
            # Scope by band as well as id, so a run only ever writes its own
            # band's venues even if ids were reused.
            venues = list(
                db.scalars(
                    select(Venue).where(
                        Venue.band_id == band_id, Venue.id.in_(venue_ids)
                    )
                )
            )
            enrichment.apply_findings(db, run, venues, findings)
            kept = sum(1 for f in run.findings if not f.applied)
            updated = sorted({f.venue_name for f in run.findings if f.applied})
            if updated:
                artists = sum(
                    1 for f in run.findings if f.field == "artist" and f.applied
                )
                fields = run.fields_filled - artists
                parts = [f"{fields} field{'s' if fields != 1 else ''} filled"]
                if artists:
                    parts.append(
                        f"{artists} artist appearance{'s' if artists != 1 else ''} noted"
                    )
                lead = (
                    f"Updated {len(updated)} of {run.venues_checked} venues "
                    f"({', '.join(parts)}): " + ", ".join(updated)
                )
            else:
                lead = f"Checked {run.venues_checked} venues — nothing new to add"
            # A "conflict" is a find that differs from what the card already
            # says — kept aside, never applied, flagged for manual checking.
            conflicts = sum(
                1
                for f in run.findings
                if not f.applied and f.old_value and f.old_value != f.new_value
            )
            other_kept = kept - conflicts
            tail = []
            if conflicts:
                tail.append(
                    f"{conflicts} conflict{'s' if conflicts != 1 else ''} "
                    "with the card to verify"
                )
            if other_kept:
                tail.append(
                    f"{other_kept} finding{'s' if other_kept != 1 else ''} "
                    "kept for review"
                )
            run.summary = lead + (". " + ", ".join(tail) + "." if tail else ".")
            run.status = "completed"
            run.note = None
            run.finished_at = _now()
            db.commit()
    except enrichment.DiscoveryError as exc:
        _mark_failed(run_id, f"Research failed: {exc}")
    except anthropic.APITimeoutError:
        _mark_failed(run_id, "The search timed out — try again.")
    except anthropic.APIStatusError as exc:
        _mark_failed(run_id, f"Claude API error: {exc.message}")
    except anthropic.APIConnectionError:
        _mark_failed(run_id, "Could not reach the Claude API")
    except Exception as exc:  # noqa: BLE001 — a run must never stay "running"
        logger.exception("research run %s crashed", run_id)
        _mark_failed(run_id, f"Research failed: {exc}")


def _run_out(run: ResearchRun) -> ResearchRunOut:
    return ResearchRunOut.model_validate(run)


@router.post("/runs", response_model=ResearchRunOut, status_code=202)
def start_run(
    background_tasks: BackgroundTasks,
    payload: ResearchStartIn | None = None,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> ResearchRunOut:
    """Start a Search & fill run — for one venue when venue_id is given,
    otherwise for the neediest batch — or return the one already running."""
    _require_api_key(band)
    _fail_stale_runs(db)
    venue_id = payload.venue_id if payload else None
    if venue_id is not None:
        venue = db.scalar(
            select(Venue).where(Venue.band_id == band.id, Venue.id == venue_id)
        )
        if venue is None:
            raise HTTPException(status_code=404, detail="Venue not found")
    active = db.scalar(
        select(ResearchRun)
        .where(ResearchRun.band_id == band.id, ResearchRun.status == "running")
        .order_by(ResearchRun.started_at.desc())
    )
    if active is not None:
        return _run_out(active)
    run = ResearchRun(note="Starting…", band_id=band.id)
    db.add(run)
    db.commit()
    db.refresh(run)
    background_tasks.add_task(
        _run_research, run.id, band.id, _api_key_for(band), venue_id
    )
    return _run_out(run)


@router.get("/runs", response_model=list[ResearchRunOut])
def list_runs(
    db: Session = Depends(get_db), band: Band = Depends(current_band)
) -> list[ResearchRunOut]:
    """Recent runs, newest first — past findings stay reviewable."""
    runs = db.scalars(
        select(ResearchRun)
        .where(ResearchRun.band_id == band.id)
        .options(selectinload(ResearchRun.findings))
        .order_by(ResearchRun.started_at.desc())
        .limit(10)
    )
    return [_run_out(run) for run in runs]


@router.get("/runs/{run_id}", response_model=ResearchRunOut)
def get_run(
    run_id: int,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> ResearchRunOut:
    # The client polls this; healing a stale run here means a stuck search
    # recovers on its own, without waiting for the next start.
    _fail_stale_runs(db)
    run = db.get(ResearchRun, run_id, options=[selectinload(ResearchRun.findings)])
    if run is None or run.band_id != band.id:
        raise HTTPException(status_code=404, detail="Run not found")
    return _run_out(run)


@router.post("/clear-stale-dates", response_model=StaleDatesReset)
def clear_stale_dates(
    db: Session = Depends(get_db), band: Band = Depends(current_band)
) -> StaleDatesReset:
    """Remove Claude-filled dates that belong to a pre-2027 edition.

    Only fields Claude filled (those carrying a confidence marker) are touched;
    values entered by hand are left alone. Each affected venue drops back to
    Discovered so it gets re-researched for the 2027 season.
    """
    target = enrichment.TARGET_SEASON_YEAR
    cleared: list[str] = []
    for venue in db.scalars(select(Venue).where(Venue.band_id == band.id)):
        marks = dict(venue.field_confidence or {})
        changed = False
        if (
            "application_deadline" in marks
            and venue.application_deadline is not None
            and venue.application_deadline.year < target
        ):
            venue.application_deadline = None
            marks.pop("application_deadline", None)
            changed = True
        if (
            "event_dates" in marks
            and venue.event_dates
            and enrichment.mentions_only_past_years(venue.event_dates)
        ):
            venue.event_dates = None
            marks.pop("event_dates", None)
            changed = True
        if changed:
            venue.field_confidence = marks or None
            venue.status = VenueStatus.discovered
            cleared.append(venue.name)
    db.commit()
    return StaleDatesReset(cleared=len(cleared), venues=sorted(cleared))
