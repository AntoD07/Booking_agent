import enum
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Date, DateTime, Enum, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class VenueStatus(str, enum.Enum):
    discovered = "discovered"
    researched = "researched"
    draft_ready = "draft_ready"
    sent = "sent"
    follow_up = "follow_up"
    confirmed = "confirmed"
    declined = "declined"
    not_a_fit = "not_a_fit"


class VenueType(str, enum.Enum):
    festival = "festival"
    venue = "venue"
    jazz_club = "jazz_club"
    bar = "bar"
    cultural_center = "cultural_center"


class DraftStatus(str, enum.Enum):
    draft = "draft"
    approved = "approved"
    sent = "sent"


class Band(Base):
    """A band with its own login and its own private pipeline.

    Every venue, reference artist, draft, and research run belongs to exactly
    one band; a band only ever sees its own. `anthropic_api_key` is null for
    bands sharing the deployment's key — they fall back to the env key — and
    set once a band brings its own.
    """

    __tablename__ = "bands"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    anthropic_api_key: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Venue(Base):
    __tablename__ = "venues"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    type: Mapped[VenueType] = mapped_column(
        Enum(VenueType, native_enum=False, length=30), default=VenueType.venue
    )
    country: Mapped[str | None] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[VenueStatus] = mapped_column(
        Enum(VenueStatus, native_enum=False, length=30), default=VenueStatus.discovered
    )
    fit_score: Mapped[float | None] = mapped_column(Float)
    booking_contact: Mapped[str | None] = mapped_column(String(200))
    contact_email: Mapped[str | None] = mapped_column(String(200))
    application_method: Mapped[str | None] = mapped_column(String(200))
    application_url: Mapped[str | None] = mapped_column(String(500))
    application_deadline: Mapped[date | None] = mapped_column(Date)
    event_dates: Mapped[str | None] = mapped_column(String(200))
    website: Mapped[str | None] = mapped_column(String(500))
    research_notes: Mapped[str | None] = mapped_column(Text)
    last_contact: Mapped[date | None] = mapped_column(Date)
    next_action: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str | None] = mapped_column(String(200))
    added_by: Mapped[str | None] = mapped_column(String(100))
    # Per-field research confidence for values filled by Claude,
    # e.g. {"contact_email": "high"}. Cleared per field when a human edits it.
    field_confidence: Mapped[dict | None] = mapped_column(JSON)
    # Per-field source URL for values filled by Claude, parallel to
    # field_confidence, e.g. {"contact_email": "https://…"}. Cleared per field
    # when a human edits it; only set when the research reported a source.
    field_sources: Mapped[dict | None] = mapped_column(JSON)
    # Period and fee proposed to this venue (schemas.Offer). NULL follows the
    # band profile's. Unused for festivals.
    offer: Mapped[dict | None] = mapped_column(JSON)
    # What the last pitch research found here (see app.brief).
    pitch_brief: Mapped[dict | None] = mapped_column(JSON)
    # When "Search & fill" last researched this venue; recently researched
    # venues are skipped so repeated runs move through the whole pipeline.
    last_researched: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who last touched this card and when — denormalized from the edit log for
    # the "Modified by" line on the card. "Claude" for research edits.
    last_modified_by: Mapped[str | None] = mapped_column(String(100))
    last_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    artists: Mapped[list["VenueArtist"]] = relationship(
        back_populates="venue", cascade="all, delete-orphan"
    )
    edits: Mapped[list["VenueEdit"]] = relationship(
        back_populates="venue", cascade="all, delete-orphan"
    )
    drafts: Mapped[list["EmailDraft"]] = relationship(
        back_populates="venue", cascade="all, delete-orphan"
    )


class Artist(Base):
    __tablename__ = "artists"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    styles: Mapped[str | None] = mapped_column(String(300))
    country_base: Mapped[str | None] = mapped_column(String(100))
    similarity: Mapped[str | None] = mapped_column(String(300))
    gig_feed_url: Mapped[str | None] = mapped_column(String(500))
    website: Mapped[str | None] = mapped_column(String(500))
    last_scanned: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)

    appearances: Mapped[list["VenueArtist"]] = relationship(
        back_populates="artist", cascade="all, delete-orphan"
    )


class VenueArtist(Base):
    """An appearance of a reference artist at a venue, optionally dated."""

    __tablename__ = "venue_artists"

    venue_id: Mapped[int] = mapped_column(
        ForeignKey("venues.id", ondelete="CASCADE"), primary_key=True
    )
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True
    )
    year: Mapped[str | None] = mapped_column(String(50))

    venue: Mapped[Venue] = relationship(back_populates="artists")
    artist: Mapped[Artist] = relationship(back_populates="appearances")

    @property
    def name(self) -> str:
        return self.artist.name


class VenueEdit(Base):
    """One recorded change to a venue card — who did what, and when.

    `action` is a coarse verb (created / updated / status / artist_added /
    artist_removed). `changes` holds the structured detail the UI renders,
    localised client-side: for edits, a list of {field, from, to}; for an
    artist appearance, {artist, year}. `venue_name` is kept denormalised so
    the log stays readable if the venue is later deleted.
    """

    __tablename__ = "venue_edits"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), index=True
    )
    venue_id: Mapped[int | None] = mapped_column(
        ForeignKey("venues.id", ondelete="SET NULL"), index=True
    )
    venue_name: Mapped[str] = mapped_column(String(200))
    editor: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(20))
    changes: Mapped[list | dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    venue: Mapped["Venue"] = relationship(back_populates="edits")


class EmailDraft(Base):
    __tablename__ = "email_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), index=True
    )
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    # Page Claude used to ground the opening personalisation line, if any.
    source: Mapped[str | None] = mapped_column(String(500))
    # The research behind this draft (see app.brief), for the reviewer.
    brief: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[DraftStatus] = mapped_column(
        Enum(DraftStatus, native_enum=False, length=20), default=DraftStatus.draft
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    venue: Mapped[Venue] = relationship(back_populates="drafts")


class BandProfile(Base):
    """A band's own details, reused in every pitch draft — one row per band.
    The fixed pitch prose lives in app.drafting; this holds only the parts
    that change without a redeploy — who signs, contact, and the links (live
    videos, EPK) that get updated as the album rolls out."""

    __tablename__ = "band_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), unique=True, index=True
    )
    band_name: Mapped[str] = mapped_column(String(120), default="Gipsy Tonic")
    signature_name: Mapped[str] = mapped_column(String(120), default="Antony Doukhan")
    phone: Mapped[str | None] = mapped_column(String(60))
    email: Mapped[str | None] = mapped_column(String(200))
    website: Mapped[str | None] = mapped_column(String(200))
    instagram: Mapped[str | None] = mapped_column(String(120))
    # A studio video, the album teaser, and the EPK link. Neither video is
    # live: the email always says the first was filmed in our studio.
    video1_url: Mapped[str | None] = mapped_column(String(500))
    video2_url: Mapped[str | None] = mapped_column(String(500))
    epk_url: Mapped[str | None] = mapped_column(String(500))
    # Takes the studio video's place once there is one.
    live_video_url: Mapped[str | None] = mapped_column(String(500))
    live_video_title: Mapped[str | None] = mapped_column(String(200))
    video1_title: Mapped[str | None] = mapped_column(String(200))
    video2_title: Mapped[str | None] = mapped_column(String(200))
    # The band's own introductions, {"modern_fr": "..."}; a missing key means
    # the default from app.drafting.
    presentations: Mapped[dict | None] = mapped_column(JSON)
    # Default period and fee proposed to venues (schemas.Offer).
    offer: Mapped[dict | None] = mapped_column(JSON)
    # AI model that prepares pitches; NULL means drafting.DEFAULT_PITCH_MODEL.
    pitch_model: Mapped[str | None] = mapped_column(String(60))
    # Full email templates from before pitches were assembled from parts. No
    # longer used; kept so nobody's old wording is lost.
    template_fr: Mapped[str | None] = mapped_column(Text)
    template_en: Mapped[str | None] = mapped_column(Text)
    # What Claude is told about the band, and the master prompt for pitches. NULL means
    # "use the default from app.voice".
    about: Mapped[str | None] = mapped_column(Text)
    tone: Mapped[str | None] = mapped_column(Text)
    # The band's members, offered as the "who's editing" picker after login.
    members: Mapped[list | None] = mapped_column(JSON)


class ResearchRun(Base):
    """One click of "Search & fill": a batch of venues researched by Claude."""

    __tablename__ = "research_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    band_id: Mapped[int] = mapped_column(
        ForeignKey("bands.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="running")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    venues_checked: Mapped[int] = mapped_column(default=0)
    fields_filled: Mapped[int] = mapped_column(default=0)
    # Latest progress step while running; a human-readable recap when done.
    note: Mapped[str | None] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)

    findings: Mapped[list["ResearchFinding"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class ResearchFinding(Base):
    """A single fact Claude found for a venue, and whether it was applied."""

    __tablename__ = "research_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE")
    )
    venue_id: Mapped[int | None] = mapped_column(
        ForeignKey("venues.id", ondelete="SET NULL")
    )
    # Kept denormalized so findings stay readable after a venue is deleted.
    venue_name: Mapped[str] = mapped_column(String(200))
    field: Mapped[str] = mapped_column(String(50))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(String(10))
    source: Mapped[str | None] = mapped_column(String(500))
    # False when the venue already had a human-verified value we kept.
    applied: Mapped[bool] = mapped_column(default=True)

    run: Mapped[ResearchRun] = relationship(back_populates="findings")
