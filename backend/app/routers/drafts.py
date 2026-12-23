"""Pitch drafts and the band profile they draw on.

Drafting researches the venue (app.brief), then assembles the email
(app.drafting). It takes minutes, so it runs as a background job to poll.
Nothing is ever sent from here — a draft moves draft → approved → sent only
when a human moves it, and "sent" simply records that the band sent it.
"""

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from typing import get_args

import anthropic
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import brief as briefs
from app import drafting, enrichment
from app.config import anthropic_api_key
from app.db import SessionLocal, get_db
from app.discovery import DiscoveryError
from app.draft_checks import blocking_failures, check_draft
from app.models import (
    Band,
    BandProfile,
    DraftStatus,
    EmailDraft,
    Venue,
    VenueArtist,
    VenueStatus,
)
from app.schemas import (
    BandProfileOut,
    BandProfileUpdate,
    DraftJobOut,
    DraftRequest,
    EmailDraftOut,
    EmailDraftUpdate,
    Offer,
    PitchModel,
)
from app.security import current_band
from app.voice import DEFAULT_TONE, default_about, voice_of

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["drafts"])

# Once we have a draft the venue is at least "Draft ready"; generating one for
# an earlier card advances it, but never drags a further-along card backwards.
_PRE_DRAFT = {VenueStatus.discovered, VenueStatus.researched}


def _api_key_for(band: Band) -> str | None:
    """The band's own key when it has one, otherwise the shared env key."""
    return band.anthropic_api_key or anthropic_api_key()


def _get_profile(db: Session, band: Band) -> BandProfile:
    """This band's profile row, created with sensible defaults on first access."""
    profile = db.scalar(
        select(BandProfile).where(BandProfile.band_id == band.id)
    )
    if profile is None:
        profile = BandProfile(band_id=band.id, band_name=band.name)
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def _pitch_model(profile: BandProfile) -> str:
    """The chosen model, unless it has since been withdrawn from the list."""
    if profile.pitch_model in get_args(PitchModel):
        return profile.pitch_model
    return drafting.DEFAULT_PITCH_MODEL


def _draft_out(draft: EmailDraft) -> EmailDraftOut:
    out = EmailDraftOut.model_validate(draft)
    out.checks = check_draft(draft.subject, draft.body, draft.source, draft.brief)
    return out


def _profile_out(profile: BandProfile) -> BandProfileOut:
    """Serialise a profile, adding the current default texts so the panel
    can pre-fill its editors and offer a reset."""
    return BandProfileOut(
        band_name=profile.band_name,
        signature_name=profile.signature_name,
        phone=profile.phone,
        email=profile.email,
        website=profile.website,
        instagram=profile.instagram,
        video1_url=profile.video1_url,
        video2_url=profile.video2_url,
        epk_url=profile.epk_url,
        live_video_url=profile.live_video_url,
        live_video_title=profile.live_video_title,
        video1_title=profile.video1_title,
        video2_title=profile.video2_title,
        presentations=profile.presentations or {},
        default_presentations=drafting.default_presentations(profile.band_name),
        offer=Offer.model_validate(profile.offer or {}),
        pitch_model=_pitch_model(profile),
        pitch_models=list(get_args(PitchModel)),
        about=profile.about,
        tone=profile.tone,
        default_about=default_about(profile.band_name),
        default_tone=DEFAULT_TONE,
        members=profile.members or [],
    )


def _get_venue(db: Session, band: Band, venue_id: int) -> Venue:
    venue = db.get(
        Venue,
        venue_id,
        options=[selectinload(Venue.artists).selectinload(VenueArtist.artist)],
    )
    if venue is None or venue.band_id != band.id:
        raise HTTPException(status_code=404, detail="Venue not found")
    return venue


def _get_draft(db: Session, band: Band, draft_id: int) -> EmailDraft:
    draft = db.get(EmailDraft, draft_id)
    if draft is None or draft.band_id != band.id:
        raise HTTPException(status_code=404, detail="Draft not found")
    return draft


@router.get("/band-profile", response_model=BandProfileOut)
def get_band_profile(
    db: Session = Depends(get_db), band: Band = Depends(current_band)
) -> BandProfileOut:
    return _profile_out(_get_profile(db, band))


@router.put("/band-profile", response_model=BandProfileOut)
def update_band_profile(
    payload: BandProfileUpdate,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> BandProfileOut:
    profile = _get_profile(db, band)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return _profile_out(profile)


@router.get("/venues/{venue_id}/drafts", response_model=list[EmailDraftOut])
def list_drafts(
    venue_id: int,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> list[EmailDraftOut]:
    _get_venue(db, band, venue_id)  # 404 for an unknown venue / other band
    return [
        _draft_out(draft)
        for draft in db.scalars(
            select(EmailDraft)
            .where(EmailDraft.venue_id == venue_id, EmailDraft.band_id == band.id)
            .order_by(EmailDraft.created_at.desc(), EmailDraft.id.desc())
        )
    ]


# In memory like the scans' (single worker): a restart loses a running job,
# never a finished draft.
_jobs: dict[str, dict] = {}
_jobs_lock = Lock()
_JOB_TTL = timedelta(hours=2)


def _new_job(band_id: int) -> str:
    now = datetime.now(timezone.utc)
    job_id = uuid.uuid4().hex
    with _jobs_lock:
        for old in [i for i, j in _jobs.items() if j["created_at"] < now - _JOB_TTL]:
            del _jobs[old]
        _jobs[job_id] = {"status": "running", "band_id": band_id, "created_at": now}
    return job_id


def _update_job(job_id: str, **values) -> None:
    with _jobs_lock:
        if job_id in _jobs:
            _jobs[job_id].update(values)


def _run_draft(
    job_id: str, band_id: int, venue_id: int, api_key: str | None, force: bool
) -> None:
    """Research the venue, then assemble and store the draft. No database
    session stays open during the research, which takes minutes."""
    try:
        with SessionLocal() as db:
            band = db.get(Band, band_id)
            venue = _get_venue(db, band, venue_id)
            profile = _get_profile(db, band)
        if force and venue.pitch_brief:
            found = venue.pitch_brief
        else:
            offer = Offer.model_validate(venue.offer or profile.offer or {})
            language = drafting.draft_language(venue.country)
            found = briefs.research_brief(
                venue,
                language,
                voice_of(profile),
                _pitch_model(profile),
                introduction=drafting.presentation(profile, True, language),
                has_live_video=bool((profile.live_video_url or "").strip()),
                with_fee=bool(offer.fee_min or offer.fee_max),
                api_key=api_key,
                progress=lambda note: _update_job(job_id, note=note),
            )
        with SessionLocal() as db:
            venue = _get_venue(db, db.get(Band, band_id), venue_id)
            venue.pitch_brief = found
            enrichment.add_program_links_to_notes(venue, found["program_links"])
            if found["contact_email"] and not venue.contact_email:
                venue.contact_email = found["contact_email"]
                venue.field_confidence = {
                    **(venue.field_confidence or {}),
                    "contact_email": "high",
                }
                venue.field_sources = {
                    **(venue.field_sources or {}),
                    "contact_email": found["booking_url"],
                }
            if found["fit"] == "poor" and not force:
                db.commit()
                _update_job(job_id, status="warned", message=found["fit_reason"])
                return
            subject, body = drafting.assemble(venue, profile, found)
            # For the checks: these must never pass for live recordings.
            found = {**found, "videos": drafting.studio_videos(profile)}
            draft = EmailDraft(
                band_id=band_id,
                venue_id=venue_id,
                subject=subject,
                body=body,
                source=found["hook_source"],
                brief=found,
            )
            db.add(draft)
            # Generating a draft does NOT advance the card: it only moves to
            # "Draft ready" once the band validates it (see update_draft).
            db.commit()
            db.refresh(draft)
            _update_job(job_id, status="done", draft=_draft_out(draft))
    except HTTPException as exc:
        _update_job(job_id, status="failed", message=str(exc.detail))
    except DiscoveryError as exc:
        _update_job(job_id, status="failed", message=f"Research failed: {exc}")
    except anthropic.APITimeoutError:
        _update_job(job_id, status="failed", message="Timed out. Try again.")
    except anthropic.APIStatusError as exc:
        _update_job(
            job_id, status="failed", message=f"Claude API error: {exc.message}"
        )
    except anthropic.APIConnectionError:
        _update_job(job_id, status="failed", message="Could not reach the Claude API")
    except Exception as exc:  # noqa: BLE001 — a job must never stay "running"
        logger.exception("draft job %s crashed", job_id)
        _update_job(job_id, status="failed", message=f"Drafting failed: {exc}")


@router.post(
    "/venues/{venue_id}/drafts", response_model=DraftJobOut, status_code=202
)
def generate_draft(
    venue_id: int,
    background_tasks: BackgroundTasks,
    payload: DraftRequest | None = None,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> DraftJobOut:
    """Start drafting a pitch for this venue; poll the job for the result."""
    venue = _get_venue(db, band, venue_id)
    profile = _get_profile(db, band)
    payload = payload or DraftRequest()
    if payload.offer is not None:
        # Remembered on the card, unless it is just the band's usual terms.
        usual = Offer.model_validate(profile.offer or {})
        same = payload.offer == usual
        venue.offer = None if same else payload.offer.model_dump()
        db.commit()
    job_id = _new_job(band.id)
    background_tasks.add_task(
        _run_draft, job_id, band.id, venue_id, _api_key_for(band), payload.force
    )
    return DraftJobOut(job_id=job_id, status="running")


@router.get("/draft-jobs/{job_id}", response_model=DraftJobOut)
def draft_job(job_id: str, band: Band = Depends(current_band)) -> DraftJobOut:
    with _jobs_lock:
        job = dict(_jobs.get(job_id) or {})
    if job.get("band_id") != band.id:
        raise HTTPException(status_code=404, detail="Draft job not found")
    return DraftJobOut(
        job_id=job_id,
        status=job["status"],
        note=job.get("note"),
        message=job.get("message"),
        draft=job.get("draft"),
    )


@router.patch("/drafts/{draft_id}", response_model=EmailDraftOut)
def update_draft(
    draft_id: int,
    payload: EmailDraftUpdate,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> EmailDraftOut:
    draft = _get_draft(db, band, draft_id)
    fields = payload.model_dump(exclude_unset=True, exclude={"override"})
    edited = any(
        key in fields and fields[key] != getattr(draft, key)
        for key in ("subject", "body")
    )
    # An approval, given knowingly, covers the exact text it was given for.
    cleared = draft.status != DraftStatus.draft and not edited
    for field, value in fields.items():
        setattr(draft, field, value)
    new_status = fields.get("status")
    if new_status == DraftStatus.approved and payload.override:
        cleared = True
    failures = blocking_failures(
        check_draft(draft.subject, draft.body, draft.source, draft.brief)
    )
    if failures and not cleared and new_status in {DraftStatus.approved, DraftStatus.sent}:
        reasons = ", ".join(f"{c.code} {c.detail or ''}".strip() for c in failures)
        raise HTTPException(status_code=422, detail=f"Incomplete email: {reasons}")
    if failures and not cleared and draft.status == DraftStatus.approved:
        draft.status = DraftStatus.draft  # an edit broke an approved email
    # Validating a draft is what advances the card to "Draft ready" — never the
    # mere act of generating one.
    if new_status == DraftStatus.approved:
        venue = db.get(Venue, draft.venue_id)
        if venue is not None and venue.status in _PRE_DRAFT:
            venue.status = VenueStatus.draft_ready
    # Marking a draft "sent" reflects that the band actually sent it: advance
    # the venue and stamp today as the last contact.
    elif new_status == DraftStatus.sent:
        venue = db.get(Venue, draft.venue_id)
        if venue is not None:
            if venue.status in _PRE_DRAFT | {VenueStatus.draft_ready}:
                venue.status = VenueStatus.sent
            venue.last_contact = date.today()
    db.commit()
    db.refresh(draft)
    return _draft_out(draft)


@router.delete("/drafts/{draft_id}", status_code=204)
def delete_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> None:
    draft = _get_draft(db, band, draft_id)
    db.delete(draft)
    db.commit()
