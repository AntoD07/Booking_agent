import { FormEvent, useState } from "react";
import {
  UnauthorizedError,
  createVenue,
  deleteVenue,
  updateVenue,
} from "./api";
import DraftPanel from "./DraftPanel";
import VenueHistory from "./VenueHistory";
import {
  ADDED_BY_OPTIONS,
  VENUE_STATUSES,
  VENUE_TYPES,
  type Venue,
  type VenueInput,
  type VenueStatus,
  type VenueType,
} from "./types";
import { useI18n, useT } from "./i18n";
import "./VenueSheet.css";

// Current year through the season after next; a venue's saved year is
// appended at render time if it falls outside this window.
const DEADLINE_YEARS = ["2026", "2027", "2028"];

interface FormState {
  name: string;
  type: VenueType;
  status: VenueStatus;
  city: string;
  country: string;
  booking_contact: string;
  contact_email: string;
  application_method: string;
  application_url: string;
  deadline_month: string; // "01".."12" or ""
  deadline_year: string; // "2026".. or ""
  event_dates: string;
  website: string;
  research_notes: string;
  source: string;
  added_by: string;
}

/** A bare domain like "venue.fr" still needs a scheme to be a valid link. */
function toHref(url: string): string {
  const trimmed = url.trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
}

/** Every URL in the notes, as clickable chips — a textarea can't hold real
 * links, so they render just below it. Programme lines keep their year label;
 * anything else is labelled by its domain. */
function linksInNotes(notes: string): { label: string; url: string }[] {
  const out: { label: string; url: string }[] = [];
  const seen = new Set<string>();
  for (const line of notes.split("\n")) {
    for (const raw of line.match(/https?:\/\/[^\s)]+/g) ?? []) {
      const url = raw.replace(/[.,;]+$/, "");
      if (seen.has(url)) continue;
      seen.add(url);
      const programme = line.match(/Programmation\s+((?:19|20)\d{2})/i);
      let label: string;
      if (programme) {
        label = `Programmation ${programme[1]}`;
      } else {
        try {
          label = new URL(url).hostname.replace(/^www\./, "");
        } catch {
          label = url;
        }
      }
      out.push({ label, url });
    }
  }
  return out;
}

function initForm(venue: Venue | null): FormState {
  return {
    name: venue?.name ?? "",
    type: venue?.type ?? "venue",
    status: venue?.status ?? "discovered",
    city: venue?.city ?? "",
    country: venue?.country ?? "",
    booking_contact: venue?.booking_contact ?? "",
    contact_email: venue?.contact_email ?? "",
    application_method: venue?.application_method ?? "",
    application_url: venue?.application_url ?? "",
    deadline_month: venue?.application_deadline?.slice(5, 7) ?? "",
    deadline_year: venue?.application_deadline?.slice(0, 4) ?? "",
    event_dates: venue?.event_dates ?? "",
    website: venue?.website ?? "",
    research_notes: venue?.research_notes ?? "",
    source: venue?.source ?? "",
    added_by: venue?.added_by ?? "",
  };
}

function toPayload(
  form: FormState,
  confidence: Record<string, string>,
  sources: Record<string, string>,
): VenueInput {
  const text = (value: string) => value.trim() || null;
  return {
    name: form.name.trim(),
    type: form.type,
    status: form.status,
    city: text(form.city),
    country: text(form.country),
    booking_contact: text(form.booking_contact),
    contact_email: text(form.contact_email),
    application_method: text(form.application_method),
    application_url: text(form.application_url),
    // Month granularity, stored as the first of the month.
    application_deadline:
      form.deadline_month && form.deadline_year
        ? `${form.deadline_year}-${form.deadline_month}-01`
        : null,
    event_dates: text(form.event_dates),
    website: text(form.website),
    research_notes: text(form.research_notes),
    source: text(form.source),
    added_by: text(form.added_by),
    field_confidence: Object.keys(confidence).length ? confidence : null,
    field_sources: Object.keys(sources).length ? sources : null,
  };
}

interface VenueSheetProps {
  venue: Venue | null; // null → new venue
  onClose: () => void;
  /** Save succeeded; the server's response is the fresh card to display. */
  onSaved: (saved: Venue) => void;
  onDeleted: (venueId: number) => void;
  /** Refresh the board without closing the sheet (e.g. a draft moved the card). */
  onVenueChanged: () => void;
  /** Run Search & fill on this venue (closes the sheet; the dialog takes over). */
  onResearch: () => void;
  onUnauthorized: () => void;
}

export default function VenueSheet({
  venue,
  onClose,
  onSaved,
  onDeleted,
  onVenueChanged,
  onResearch,
  onUnauthorized,
}: VenueSheetProps) {
  const t = useT();
  const { lang } = useI18n();
  const [form, setForm] = useState<FormState>(() => initForm(venue));
  // What the form looked like on open; closing with unsaved edits asks first.
  const [initialForm] = useState<FormState>(() => initForm(venue));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  // Research-confidence markers for fields filled by Claude. Editing a
  // marked field clears its marker: the value is human-verified from then on.
  const [confidence, setConfidence] = useState<Record<string, string>>(
    venue?.field_confidence ?? {},
  );
  // The page Claude found each value on, parallel to confidence. Cleared with
  // the marker when the field is edited, so a stale source never lingers.
  const [sources, setSources] = useState<Record<string, string>>(
    venue?.field_sources ?? {},
  );
  function set<K extends keyof FormState>(field: K, value: FormState[K]) {
    setForm((current) => ({ ...current, [field]: value }));
    // The two deadline selects map onto the single API field.
    const confKey =
      field === "deadline_month" || field === "deadline_year"
        ? "application_deadline"
        : field;
    if (confidence[confKey]) {
      setConfidence((current) => {
        const next = { ...current };
        delete next[confKey];
        return next;
      });
    }
    if (sources[confKey]) {
      setSources((current) => {
        const next = { ...current };
        delete next[confKey];
        return next;
      });
    }
  }

  function confidenceDot(field: string) {
    const level = confidence[field];
    const source = sources[field];
    if (!level && !source) return null;
    return (
      <>
        {level && (
          <span
            className={`conf-dot conf-${level}`}
            title={t("venueSheet.filledByClaude", {
              level: t(`venueSheet.confLevel.${level}`),
            })}
          />
        )}
        {source && (
          <a
            className="field-source"
            href={source}
            target="_blank"
            rel="noreferrer"
            title={t("venueSheet.openSourcePage")}
            onClick={(e) => e.stopPropagation()}
          >
            {t("venueSheet.source")}
          </a>
        )}
      </>
    );
  }

  function fail(err: unknown) {
    if (err instanceof UnauthorizedError) {
      setError(t("venueSheet.sessionExpired"));
    } else {
      setError(err instanceof Error ? err.message : t("venueSheet.genericError"));
    }
    setBusy(false);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const payload = toPayload(form, confidence, sources);
      const saved = venue
        ? await updateVenue(venue.id, payload)
        : await createVenue(payload);
      onSaved(saved);
    } catch (err) {
      fail(err);
    }
  }

  function requestResearch() {
    // The dialog replaces the sheet, so unsaved edits get the same guard as
    // closing — otherwise stale form values could later clobber fresh research.
    const dirty = JSON.stringify(form) !== JSON.stringify(initialForm);
    if (!dirty || window.confirm(t("venueSheet.discardConfirm"))) {
      onResearch();
    }
  }

  function requestClose() {
    // Field edits only persist via Save; a stray tap on the backdrop must
    // not silently discard them.
    const dirty = JSON.stringify(form) !== JSON.stringify(initialForm);
    if (!dirty || window.confirm(t("venueSheet.discardConfirm"))) {
      onClose();
    }
  }

  async function removeVenue() {
    if (!venue) return;
    setBusy(true);
    setError(null);
    try {
      await deleteVenue(venue.id);
      onDeleted(venue.id);
    } catch (err) {
      fail(err);
    }
  }

  return (
    <div className="sheet-backdrop" onClick={requestClose}>
      <section
        className="sheet"
        role="dialog"
        aria-modal="true"
        aria-label={venue ? venue.name : t("venueSheet.newVenue")}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="sheet-header">
          <div>
            <p className="sheet-overline">
              {venue ? t("venueSheet.venue") : t("venueSheet.newVenue")}
            </p>
            <h2 className="sheet-title">
              {venue ? venue.name : t("venueSheet.addVenueTitle")}
            </h2>
            {venue && (
              <button
                type="button"
                className="sheet-research"
                title={t("board.searchFillTitle")}
                onClick={requestResearch}
              >
                {t("venueSheet.research")}
              </button>
            )}
          </div>
          <button type="button" className="sheet-close" onClick={requestClose}>
            {t("common.close")}
          </button>
        </header>

        <form className="sheet-form" onSubmit={submit}>
          <fieldset className="sheet-section">
            <legend className="sheet-legend">{t("venueSheet.essentials")}</legend>
            <div className="sheet-grid">
              <label className="field field-wide">
                <span>{t("venueSheet.name")}{confidenceDot("name")}</span>
                <input
                  value={form.name}
                  onChange={(e) => set("name", e.target.value)}
                  required
                  autoFocus={!venue}
                />
              </label>
              <label className="field">
                <span>{t("venueSheet.type")}</span>
                <select
                  value={form.type}
                  onChange={(e) => set("type", e.target.value as VenueType)}
                >
                  {VENUE_TYPES.map((type) => (
                    <option key={type} value={type}>
                      {t(`type.${type}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>{t("venueSheet.status")}</span>
                <select
                  value={form.status}
                  onChange={(e) => set("status", e.target.value as VenueStatus)}
                >
                  {VENUE_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {t(`status.${status}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>{t("venueSheet.city")}{confidenceDot("city")}</span>
                <input
                  value={form.city}
                  onChange={(e) => set("city", e.target.value)}
                />
              </label>
              <label className="field">
                <span>{t("venueSheet.country")}{confidenceDot("country")}</span>
                <input
                  value={form.country}
                  onChange={(e) => set("country", e.target.value)}
                />
              </label>
            </div>
          </fieldset>

          <fieldset className="sheet-section">
            <legend className="sheet-legend">{t("venueSheet.application")}</legend>
            <div className="sheet-grid">
              <div className="field">
                <span>{t("venueSheet.applicationDeadline")}{confidenceDot("application_deadline")}</span>
                <div className="deadline-selects">
                  <select
                    aria-label={t("venueSheet.deadlineMonth")}
                    value={form.deadline_month}
                    onChange={(e) => set("deadline_month", e.target.value)}
                  >
                    <option value="">{t("venueSheet.monthPlaceholder")}</option>
                    {Array.from({ length: 12 }, (_, index) => {
                      const value = String(index + 1).padStart(2, "0");
                      const month = new Date(2000, index, 1).toLocaleDateString(
                        lang,
                        { month: "long" },
                      );
                      return (
                        <option key={value} value={value}>
                          {month}
                        </option>
                      );
                    })}
                  </select>
                  <select
                    aria-label={t("venueSheet.deadlineYear")}
                    value={form.deadline_year}
                    onChange={(e) => set("deadline_year", e.target.value)}
                  >
                    <option value="">{t("venueSheet.yearPlaceholder")}</option>
                    {[
                      ...DEADLINE_YEARS,
                      ...(form.deadline_year &&
                      !DEADLINE_YEARS.includes(form.deadline_year)
                        ? [form.deadline_year]
                        : []),
                    ].map((year) => (
                      <option key={year} value={year}>
                        {year}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <label className="field">
                <span>{t("venueSheet.eventDates")}{confidenceDot("event_dates")}</span>
                <input
                  value={form.event_dates}
                  onChange={(e) => set("event_dates", e.target.value)}
                  placeholder={t("venueSheet.eventDatesPlaceholder")}
                />
              </label>
              <label className="field">
                <span>{t("venueSheet.howToApply")}{confidenceDot("application_method")}</span>
                <input
                  value={form.application_method}
                  onChange={(e) => set("application_method", e.target.value)}
                  placeholder={t("venueSheet.howToApplyPlaceholder")}
                />
              </label>
              <label className="field">
                <span>
                  {t("venueSheet.applicationLink")}{confidenceDot("application_url")}
                  {form.application_url.trim() && (
                    <a
                      className="field-link"
                      href={toHref(form.application_url)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {t("venueSheet.openLink")}
                    </a>
                  )}
                </span>
                <input
                  value={form.application_url}
                  onChange={(e) => set("application_url", e.target.value)}
                  inputMode="url"
                />
              </label>
            </div>
          </fieldset>

          <fieldset className="sheet-section">
            <legend className="sheet-legend">{t("venueSheet.contact")}</legend>
            <div className="sheet-grid">
              <label className="field">
                <span>{t("venueSheet.programmerContact")}{confidenceDot("booking_contact")}</span>
                <input
                  value={form.booking_contact}
                  onChange={(e) => set("booking_contact", e.target.value)}
                />
              </label>
              <label className="field">
                <span>
                  {t("venueSheet.email")}{confidenceDot("contact_email")}
                  {form.contact_email.trim() && (
                    <a
                      className="field-link"
                      href={`mailto:${form.contact_email.trim()}`}
                    >
                      {t("venueSheet.writeLink")}
                    </a>
                  )}
                </span>
                <input
                  value={form.contact_email}
                  onChange={(e) => set("contact_email", e.target.value)}
                  inputMode="email"
                />
              </label>
              <label className="field field-wide">
                <span>
                  {t("venueSheet.website")}{confidenceDot("website")}
                  {form.website.trim() && (
                    <a
                      className="field-link"
                      href={toHref(form.website)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {t("venueSheet.openLink")}
                    </a>
                  )}
                </span>
                <input
                  value={form.website}
                  onChange={(e) => set("website", e.target.value)}
                  inputMode="url"
                />
              </label>
            </div>
          </fieldset>

          <fieldset className="sheet-section">
            <legend className="sheet-legend">{t("venueSheet.notes")}</legend>
            <div className="sheet-grid">
              <div className="field field-wide">
                <span>{t("venueSheet.researchNotes")}{confidenceDot("research_notes")}</span>
                <textarea
                  value={form.research_notes}
                  onChange={(e) => set("research_notes", e.target.value)}
                  rows={4}
                />
                {linksInNotes(form.research_notes).length > 0 && (
                  <p className="notes-links">
                    {linksInNotes(form.research_notes).map((link) => (
                      <a
                        key={link.url}
                        className="notes-link"
                        href={link.url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {link.label} ↗
                      </a>
                    ))}
                  </p>
                )}
              </div>
              <label className="field">
                <span>{t("venueSheet.source")}{confidenceDot("source")}</span>
                <input
                  value={form.source}
                  onChange={(e) => set("source", e.target.value)}
                  placeholder={t("venueSheet.sourcePlaceholder")}
                />
              </label>
              <label className="field">
                <span>{t("venueSheet.addedBy")}</span>
                <select
                  value={form.added_by}
                  onChange={(e) => set("added_by", e.target.value)}
                >
                  <option value="">{t("common.none")}</option>
                  {ADDED_BY_OPTIONS.map((person) => (
                    <option key={person} value={person}>
                      {person}
                    </option>
                  ))}
                  {form.added_by &&
                    !ADDED_BY_OPTIONS.includes(
                      form.added_by as (typeof ADDED_BY_OPTIONS)[number],
                    ) && <option value={form.added_by}>{form.added_by}</option>}
                </select>
              </label>
            </div>
          </fieldset>

          {venue && (
            <DraftPanel
              venueId={venue.id}
              contactEmail={venue.contact_email}
              // Festivals ask for an edition; everyone else gets our terms.
              hasOffer={venue.type !== "festival"}
              savedOffer={venue.offer}
              onVenueChanged={onVenueChanged}
              onUnauthorized={onUnauthorized}
            />
          )}

          {venue && (
            <VenueHistory venueId={venue.id} onUnauthorized={onUnauthorized} />
          )}

          {error && <p className="sheet-error">{error}</p>}

          <div className="sheet-actions">
            <button type="submit" className="sheet-save" disabled={busy}>
              {busy
                ? t("common.saving")
                : venue
                  ? t("venueSheet.saveChanges")
                  : t("venueSheet.addVenue")}
            </button>
            {venue && !confirmingDelete && (
              <button
                type="button"
                className="sheet-delete"
                onClick={() => setConfirmingDelete(true)}
              >
                {t("venueSheet.deleteVenue")}
              </button>
            )}
            {venue && confirmingDelete && (
              <div className="sheet-confirm">
                <span>{t("venueSheet.deleteConfirm")}</span>
                <button
                  type="button"
                  className="sheet-delete sheet-delete-confirm"
                  onClick={removeVenue}
                  disabled={busy}
                >
                  {t("common.delete")}
                </button>
                <button
                  type="button"
                  className="sheet-keep"
                  onClick={() => setConfirmingDelete(false)}
                >
                  {t("venueSheet.keep")}
                </button>
              </div>
            )}
          </div>
        </form>
      </section>
    </div>
  );
}
