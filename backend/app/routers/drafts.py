"""Pitch drafts and the band profile they draw on.

Drafting fills the band's approved template for a venue (see app.drafting).
Nothing is ever sent from here — a draft moves draft → approved → sent only
when a human moves it, and "sent" simply records that the band sent it.
"""

import logging
from datetime import date

import anthropic
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import drafting, enrichment
from app.config import anthropic_api_key
from app.db import get_db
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
    EmailDraftOut,
    EmailDraftUpdate,
)
from app.security import current_band
from app.voice import DEFAULT_TONE, default_about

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
        template_fr=profile.template_fr,
        template_en=profile.template_en,
        default_template_fr=drafting.DEFAULT_TEMPLATE_FR,
        default_template_en=drafting.DEFAULT_TEMPLATE_EN,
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
) -> list[EmailDraft]:
    _get_venue(db, band, venue_id)  # 404 for an unknown venue / other band
    return list(
        db.scalars(
            select(EmailDraft)
            .where(EmailDraft.venue_id == venue_id, EmailDraft.band_id == band.id)
            .order_by(EmailDraft.created_at.desc(), EmailDraft.id.desc())
        )
    )


@router.post(
    "/venues/{venue_id}/drafts", response_model=EmailDraftOut, status_code=201
)
def generate_draft(
    venue_id: int,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> EmailDraft:
    """Draft a pitch email for this venue from the band's template.

    The body is fixed prose; only the personalisation hook and date line vary.
    The hook is written by Claude when a key is set, else left as a bracketed
    placeholder — either way it must be checked before the email is sent.
    """
    venue = _get_venue(db, band, venue_id)
    profile = _get_profile(db, band)
    try:
        subject, body, source, program_links = drafting.build_draft(
            venue, profile, api_key=_api_key_for(band)
        )
    except anthropic.APITimeoutError:
        raise HTTPException(status_code=504, detail="Drafting timed out — try again.")
    except anthropic.APIStatusError as exc:
        raise HTTPException(status_code=502, detail=f"Claude API error: {exc.message}")
    except anthropic.APIConnectionError:
        raise HTTPException(status_code=502, detail="Could not reach the Claude API")
    draft = EmailDraft(
        band_id=band.id,
        venue_id=venue.id,
        subject=subject,
        body=body,
        source=source,
    )
    db.add(draft)
    # Programme pages spotted while researching the hook land in the venue's
    # notes, so both flows leave the same paper trail on the card.
    enrichment.add_program_links_to_notes(venue, program_links)
    # Generating a draft does NOT advance the card: it only moves to "Draft
    # ready" once the band validates the draft (see update_draft below).
    db.commit()
    db.refresh(draft)
    return draft


@router.patch("/drafts/{draft_id}", response_model=EmailDraftOut)
def update_draft(
    draft_id: int,
    payload: EmailDraftUpdate,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> EmailDraft:
    draft = _get_draft(db, band, draft_id)
    fields = payload.model_dump(exclude_unset=True)
    for field, value in fields.items():
        setattr(draft, field, value)
    new_status = fields.get("status")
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
    return draft


@router.delete("/drafts/{draft_id}", status_code=204)
def delete_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    band: Band = Depends(current_band),
) -> None:
    draft = _get_draft(db, band, draft_id)
    db.delete(draft)
    db.commit()
