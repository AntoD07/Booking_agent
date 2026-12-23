export const VENUE_STATUSES = [
  "discovered",
  "researched",
  "draft_ready",
  "sent",
  "follow_up",
  "confirmed",
  "declined",
  "not_a_fit",
] as const;

export type VenueStatus = (typeof VENUE_STATUSES)[number];

export const STATUS_LABELS: Record<VenueStatus, string> = {
  discovered: "Discovered",
  researched: "Researched",
  draft_ready: "Draft ready",
  sent: "Sent",
  follow_up: "Follow-up",
  confirmed: "Confirmed",
  declined: "Declined",
  not_a_fit: "Not a fit",
};

export const VENUE_TYPES = [
  "festival",
  "venue",
  "jazz_club",
  "bar",
  "cultural_center",
] as const;

export type VenueType = (typeof VENUE_TYPES)[number];

export const TYPE_LABELS: Record<VenueType, string> = {
  festival: "Festival",
  venue: "Venue",
  jazz_club: "Jazz club",
  bar: "Bar",
  cultural_center: "Cultural center",
};

export interface VenueArtistAppearance {
  artist_id: number;
  name: string;
  year: string | null;
}

/** Payload for creating or updating a venue — everything but id/artists.
 * fit_score, last_contact, region, and next_action stay server-side but are
 * no longer edited in the sheet, so the payload omits them (PATCH leaves
 * absent fields alone). */
export interface VenueInput {
  name: string;
  type: VenueType;
  country: string | null;
  city: string | null;
  status: VenueStatus;
  booking_contact: string | null;
  contact_email: string | null;
  application_method: string | null;
  application_url: string | null;
  application_deadline: string | null;
  event_dates: string | null;
  website: string | null;
  research_notes: string | null;
  source: string | null;
  added_by: string | null;
  /** Per-field research confidence for values filled by Claude. */
  field_confidence: Record<string, string> | null;
  /** Per-field source URL for values filled by Claude, parallel to confidence. */
  field_sources: Record<string, string> | null;
}

/** Known team members for the "Added by" picker; extend as the team grows. */
export const ADDED_BY_OPTIONS = ["Antony", "Claude"] as const;

export interface Artist {
  id: number;
  name: string;
  /** When this artist's gigs were last scanned for venues (ISO), if ever. */
  last_scanned: string | null;
}

/** A venue Claude found while scouting a reference artist's gigs. */
export interface Suggestion {
  name: string;
  type: VenueType;
  city: string | null;
  country: string | null;
  website: string | null;
  artist: string | null;
  /** Year of the reference-artist appearance, for grouping (artist scans). */
  year: string | null;
  event_dates: string | null;
  source_url: string | null;
  already_in_pipeline: boolean;
  matched_venue_id: number | null;
  matched_venue_name: string | null;
}

/** A fact Claude found for a venue during a Search & fill run. */
export interface ResearchFinding {
  id: number;
  venue_id: number | null;
  venue_name: string;
  field: string;
  old_value: string | null;
  new_value: string;
  confidence: string;
  source: string | null;
  /** False when a human-entered value was kept instead. */
  applied: boolean;
}

export interface ResearchRun {
  id: number;
  status: "running" | "completed" | "failed";
  started_at: string;
  finished_at: string | null;
  venues_checked: number;
  fields_filled: number;
  /** Latest progress step, shown live while the run is going. */
  note: string | null;
  summary: string | null;
  error: string | null;
  findings: ResearchFinding[];
}

export const DRAFT_STATUSES = ["draft", "approved", "sent"] as const;
export type DraftStatus = (typeof DRAFT_STATUSES)[number];

export const DRAFT_STATUS_LABELS: Record<DraftStatus, string> = {
  draft: "Draft",
  approved: "Approved",
  sent: "Sent",
};

/** A pitch email built from the band template for one venue. */
export interface EmailDraft {
  id: number;
  venue_id: number;
  subject: string;
  body: string;
  /** Page Claude used to ground the opening line, if any. */
  source: string | null;
  brief: PitchBrief | null;
  checks: DraftCheck[];
  status: DraftStatus;
  created_at: string;
}

/** Period ("YYYY-MM") and fee proposed to a venue that books all year. */
export interface Offer {
  period_start: string | null;
  period_end: string | null;
  fee_min: number | null;
  fee_max: number | null;
  currency: "EUR" | "CHF" | "GBP";
}

export type PresentationKey =
  | "modern_fr"
  | "manouche_fr"
  | "modern_en"
  | "manouche_en";

/** What the research found about a venue before drafting. */
export interface PitchBrief {
  fit: "good" | "doubtful" | "poor";
  fit_reason: string | null;
  booking_url: string | null;
  contact_name: string | null;
  contact_email: string | null;
  accepted_styles: string | null;
  season_months: [number, number] | null;
  concert_days: string[];
  requested: { item: string; in_email: boolean }[];
  hook: string | null;
  hook_fact: string | null;
}

/** One control on a draft; a failed blocking one forbids sending. */
export interface DraftCheck {
  code: string;
  ok: boolean;
  blocking: boolean;
  detail: string | null;
}

export interface DraftJob {
  job_id: string;
  status: "running" | "done" | "warned" | "failed";
  note: string | null;
  message: string | null;
  draft: EmailDraft | null;
}

/** The band's own details, reused in every pitch. */
export interface BandProfile {
  band_name: string;
  signature_name: string;
  phone: string | null;
  email: string | null;
  website: string | null;
  instagram: string | null;
  video1_url: string | null;
  video2_url: string | null;
  epk_url: string | null;
  live_video_url: string | null;
  live_video_title: string | null;
  video1_title: string | null;
  video2_title: string | null;
  /** Introductions: only those the band changed, and the defaults. */
  presentations: Partial<Record<PresentationKey, string>>;
  default_presentations: Record<PresentationKey, string>;
  /** Usual period and fee proposed to concert venues. */
  offer: Offer;
  /** AI model preparing pitches, among the ones the server accepts. */
  pitch_model: string;
  pitch_models: string[];
  /** What Claude is told about the band and how to write; same null rule. */
  about: string | null;
  tone: string | null;
  default_about: string;
  default_tone: string;
  members: string[];
}

/** One field change inside an edit-history entry. */
export interface FieldChange {
  field: string;
  from: string | null;
  to: string | null;
}

/** One entry in a venue card's change history. */
export interface VenueEdit {
  id: number;
  venue_id: number | null;
  editor: string | null;
  action: "created" | "updated" | "status" | "artist_added" | "artist_removed";
  changes: FieldChange[] | { artist?: string; year?: string | null } | null;
  created_at: string;
}

export interface Venue {
  id: number;
  name: string;
  type: VenueType;
  country: string | null;
  region: string | null;
  city: string | null;
  status: VenueStatus;
  fit_score: number | null;
  booking_contact: string | null;
  contact_email: string | null;
  application_method: string | null;
  application_url: string | null;
  application_deadline: string | null;
  event_dates: string | null;
  website: string | null;
  research_notes: string | null;
  last_contact: string | null;
  next_action: string | null;
  source: string | null;
  added_by: string | null;
  field_confidence: Record<string, string> | null;
  field_sources: Record<string, string> | null;
  last_modified_by: string | null;
  last_modified_at: string | null;
  /** Terms proposed here; null follows the band profile. */
  offer: Offer | null;
  artists: VenueArtistAppearance[];
}
