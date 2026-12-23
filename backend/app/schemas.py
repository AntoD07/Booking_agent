from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.countries import normalize_country
from app.links import clean_url
from app.models import DraftStatus, VenueStatus, VenueType


def _require_name(value: str | None) -> str:
    if value is None or not value.strip():
        raise ValueError("name must not be blank")
    return value.strip()


def _canonical_country(value: str | None) -> str | None:
    """Every write path stores one spelling per country ("Suisse" →
    "Switzerland"), so the board's country filter never shows twins."""
    return normalize_country(value)


class Offer(BaseModel):
    """Period and indicative fee proposed to a venue that books all year.
    Without a fee, the email does not mention one."""

    period_start: str | None = Field(default=None, pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    period_end: str | None = Field(default=None, pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    fee_min: int | None = Field(default=None, gt=0, le=1_000_000)
    fee_max: int | None = Field(default=None, gt=0, le=1_000_000)
    currency: Literal["EUR", "CHF", "GBP"] = "EUR"

    @model_validator(mode="after")
    def _in_order(self) -> "Offer":
        if self.period_start and self.period_end and self.period_start > self.period_end:
            self.period_start, self.period_end = self.period_end, self.period_start
        if self.fee_min and self.fee_max and self.fee_min > self.fee_max:
            self.fee_min, self.fee_max = self.fee_max, self.fee_min
        return self


class DraftRequest(BaseModel):
    """What to propose in this draft; also remembered on the venue."""

    offer: Offer | None = None
    # Draft despite a "does not suit us" warning, reusing that research.
    force: bool = False


class DraftCheck(BaseModel):
    """One control on a draft. A failed blocking one forbids sending."""

    code: str
    ok: bool
    blocking: bool
    detail: str | None = None


class VenueBase(BaseModel):
    name: str
    type: VenueType = VenueType.venue
    country: str | None = None
    region: str | None = None
    city: str | None = None
    status: VenueStatus = VenueStatus.discovered
    fit_score: float | None = None
    booking_contact: str | None = None
    contact_email: str | None = None
    application_method: str | None = None
    application_url: str | None = None
    application_deadline: date | None = None
    event_dates: str | None = None
    website: str | None = None
    research_notes: str | None = None
    last_contact: date | None = None
    next_action: str | None = None
    source: str | None = None
    added_by: str | None = None
    field_confidence: dict[str, str] | None = None
    field_sources: dict[str, str] | None = None

    _validate_name = field_validator("name")(_require_name)
    _validate_country = field_validator("country")(_canonical_country)


class VenueCreate(VenueBase):
    pass


class VenueUpdate(BaseModel):
    name: str | None = None
    type: VenueType | None = None
    country: str | None = None
    region: str | None = None
    city: str | None = None
    status: VenueStatus | None = None
    fit_score: float | None = None
    booking_contact: str | None = None
    contact_email: str | None = None
    application_method: str | None = None
    application_url: str | None = None
    application_deadline: date | None = None
    event_dates: str | None = None
    website: str | None = None
    research_notes: str | None = None
    last_contact: date | None = None
    next_action: str | None = None
    source: str | None = None
    added_by: str | None = None
    field_confidence: dict[str, str] | None = None
    field_sources: dict[str, str] | None = None

    # PATCH omitting name is fine, but an explicit blank/null name would
    # violate the not-null column, so reject it up front.
    _validate_name = field_validator("name")(_require_name)
    _validate_country = field_validator("country")(_canonical_country)


class VenueArtistOut(BaseModel):
    """A reference-artist appearance at a venue (name + optional year/edition)."""

    model_config = ConfigDict(from_attributes=True)

    artist_id: int
    name: str
    year: str | None = None


class AppearanceCreate(BaseModel):
    name: str
    year: str | None = None

    _validate_name = field_validator("name")(_require_name)


class VenueOut(VenueBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    last_modified_by: str | None = None
    last_modified_at: datetime | None = None
    offer: Offer | None = None
    artists: list[VenueArtistOut] = []


class VenueEditOut(BaseModel):
    """One entry in a venue's change history."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    venue_id: int | None
    editor: str | None
    action: str
    changes: list | dict | None
    created_at: datetime


class ArtistBase(BaseModel):
    name: str
    styles: str | None = None
    country_base: str | None = None
    similarity: str | None = None
    gig_feed_url: str | None = None
    website: str | None = None
    last_scanned: datetime | None = None
    notes: str | None = None


class ArtistCreate(ArtistBase):
    pass


class ArtistUpdate(BaseModel):
    name: str | None = None
    styles: str | None = None
    country_base: str | None = None
    similarity: str | None = None
    gig_feed_url: str | None = None
    website: str | None = None
    last_scanned: datetime | None = None
    notes: str | None = None


class ArtistOut(ArtistBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class EmailDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    venue_id: int
    subject: str
    body: str
    source: str | None
    brief: dict | None = None
    checks: list[DraftCheck] = []
    status: DraftStatus
    created_at: datetime


class DraftJobOut(BaseModel):
    job_id: str
    status: Literal["running", "done", "warned", "failed"]
    note: str | None = None
    # Why it failed, or why this venue may not suit us ("warned").
    message: str | None = None
    draft: EmailDraftOut | None = None


class EmailDraftUpdate(BaseModel):
    """Edit a draft's text or move it draft → approved → sent (all by hand)."""

    subject: str | None = None
    body: str | None = None
    status: DraftStatus | None = None
    # Approve despite failed checks: the band has read them and accepts them.
    override: bool = False

    @field_validator("subject", "body")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


PresentationKey = Literal["modern_fr", "manouche_fr", "modern_en", "manouche_en"]
# Every model offered must accept the request built in discovery._create_message
# (adaptive thinking, effort, web search and fetch).
PitchModel = Literal["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]


class BandProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    band_name: str
    signature_name: str
    phone: str | None
    email: str | None
    website: str | None
    instagram: str | None
    video1_url: str | None
    video2_url: str | None
    epk_url: str | None
    live_video_url: str | None
    live_video_title: str | None
    video1_title: str | None
    video2_title: str | None
    # The band's introductions: own ones (only what was changed) and defaults.
    presentations: dict[str, str]
    default_presentations: dict[str, str]
    offer: Offer
    pitch_model: str
    pitch_models: list[str]
    # What Claude is told about the band and how to write; same null rule.
    about: str | None
    tone: str | None
    default_about: str
    default_tone: str
    members: list[str] = []

    @field_validator("members", mode="before")
    @classmethod
    def _members_default(cls, value: list[str] | None) -> list[str]:
        return value or []


class BandProfileUpdate(BaseModel):
    band_name: str | None = None
    signature_name: str | None = None
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    instagram: str | None = None
    video1_url: str | None = None
    video2_url: str | None = None
    epk_url: str | None = None
    live_video_url: str | None = Field(default=None, max_length=500)
    live_video_title: str | None = Field(default=None, max_length=200)
    video1_title: str | None = Field(default=None, max_length=200)
    video2_title: str | None = Field(default=None, max_length=200)
    presentations: dict[PresentationKey, str] | None = None
    offer: Offer | None = None
    pitch_model: PitchModel | None = None
    # A blank/whitespace text is stored as NULL, i.e. back to the default.
    # Capped because both are sent with every Claude call.
    about: str | None = Field(default=None, max_length=5000)
    tone: str | None = Field(default=None, max_length=10000)
    members: list[str] | None = None

    @field_validator("live_video_url", "video1_url", "video2_url")
    @classmethod
    def _without_tracking(cls, value: str | None) -> str | None:
        return clean_url(value) if value else value

    @field_validator("presentations")
    @classmethod
    def _only_own_presentations(cls, value: dict | None) -> dict | None:
        kept = {k: v.strip()[:2000] for k, v in (value or {}).items() if v.strip()}
        return kept or None

    @field_validator("about", "tone")
    @classmethod
    def _blank_text_is_default(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            return None
        return value

    @field_validator("band_name", "signature_name")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value.strip() if value is not None else value

    @field_validator("members")
    @classmethod
    def _clean_members(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        seen: list[str] = []
        for name in value:
            name = (name or "").strip()
            if name and name.lower() not in {n.lower() for n in seen}:
                seen.append(name)
        return seen


class DiscoveryRequest(BaseModel):
    """Reference artists to scan, by name (from the table or free text)."""

    artists: list[str]

    @field_validator("artists")
    @classmethod
    def _one_to_five_names(cls, value: list[str]) -> list[str]:
        names = [name.strip() for name in value if name and name.strip()]
        if not 1 <= len(names) <= 5:
            raise ValueError("give one to five reference artist names")
        return names


class GeneralScanRequest(BaseModel):
    """Parameters for a general scan: what to look for, where, and when."""

    region: str
    event_type: VenueType | None = None
    period: str | None = None

    _validate_region = field_validator("region")(_require_name)


class SuggestionOut(BaseModel):
    """A venue Claude found, plus whether it's already in the pipeline."""

    name: str
    type: VenueType
    city: str | None = None
    country: str | None = None
    website: str | None = None
    artist: str | None = None
    # Year of the reference-artist appearance (artist scans), for grouping.
    year: str | None = None
    event_dates: str | None = None
    source_url: str | None = None
    already_in_pipeline: bool = False
    matched_venue_id: int | None = None
    matched_venue_name: str | None = None


class DiscoveryOut(BaseModel):
    suggestions: list[SuggestionOut]


class ScanStarted(BaseModel):
    """A scan accepted for background processing; poll the job for results."""

    job_id: str


class ScanJobOut(BaseModel):
    job_id: str
    status: str  # running | done | failed
    error: str | None = None
    # Latest progress step, shown live while the scan runs.
    note: str | None = None
    suggestions: list[SuggestionOut] | None = None


class SuggestionAccept(BaseModel):
    """An accepted suggestion, to be turned into a pipeline venue."""

    name: str
    type: VenueType = VenueType.venue
    city: str | None = None
    country: str | None = None
    website: str | None = None
    artist: str | None = None
    year: str | None = None
    event_dates: str | None = None
    source_url: str | None = None
    # Where the lead came from; defaults to the artist hook when absent.
    source: str | None = None

    _validate_name = field_validator("name")(_require_name)
    _validate_country = field_validator("country")(_canonical_country)


class ResearchFindingOut(BaseModel):
    """A fact Claude found for a venue during a Search & fill run."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    venue_id: int | None
    venue_name: str
    field: str
    old_value: str | None
    new_value: str
    confidence: str
    source: str | None
    applied: bool


class ResearchStarted(BaseModel):
    run_id: int


class ResearchStartIn(BaseModel):
    """Optional target: research this one venue instead of the neediest batch."""

    venue_id: int | None = None


class StaleDatesReset(BaseModel):
    """Outcome of clearing Claude-filled dates from a past edition."""

    cleared: int
    venues: list[str]


class ResearchRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str  # running | completed | failed
    started_at: datetime
    finished_at: datetime | None
    venues_checked: int
    fields_filled: int
    note: str | None
    summary: str | None
    error: str | None
    findings: list[ResearchFindingOut] = []


class LoginRequest(BaseModel):
    band_name: str
    password: str

    _validate_band = field_validator("band_name")(_require_name)


class SessionOut(BaseModel):
    """Who the current session is signed in as."""

    authenticated: bool = True
    band_name: str
    editor: str | None = None


class EditorSet(BaseModel):
    """Pick the bandmate name this device edits under."""

    name: str

    _validate_name = field_validator("name")(_require_name)


class RegisterBandRequest(BaseModel):
    """Create (or reset the password of) a band. Gated by the owner secret."""

    admin_password: str
    band_name: str
    password: str

    _validate_band = field_validator("band_name")(_require_name)

    @field_validator("password")
    @classmethod
    def _min_length(cls, value: str) -> str:
        if len(value) < 6:
            raise ValueError("password must be at least 6 characters")
        return value


class RegisterBandOut(BaseModel):
    ok: bool = True
    band_name: str
    created: bool  # True if newly created, False if an existing band's password was reset
