import { useEffect, useMemo, useRef, useState } from "react";
import {
  UnauthorizedError,
  deleteDraft,
  fetchBandProfile,
  fetchDraftJob,
  fetchDrafts,
  startDraft,
  updateDraft,
} from "./api";
import OfferFields from "./OfferFields";
import type { DraftJob, DraftStatus, EmailDraft, Offer } from "./types";
import { useI18n } from "./i18n";
import "./DraftPanel.css";

interface DraftPanelProps {
  venueId: number;
  /** Prefilled as the recipient of the "Open in email" link, if known. */
  contactEmail: string | null;
  /** Whether we propose a period and a fee here (not to festivals). */
  hasOffer: boolean;
  /** This venue's own terms; null follows the band profile. */
  savedOffer: Offer | null;
  /** Validating or sending moves the card; let the board reload. */
  onVenueChanged: () => void;
  onUnauthorized: () => void;
}

const POLL_MS = 3000;
// The server stops the research after five minutes (twice, if it retries).
const MAX_WAIT_MS = 11 * 60 * 1000;

function formatCreated(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

interface DraftReviewProps {
  draft: EmailDraft;
  lang: string;
  t: (key: string, vars?: Record<string, string | number>) => string;
}

/** The controls on a draft and what the research found, for the reviewer. */
function DraftReview({ draft, lang, t }: DraftReviewProps) {
  const brief = draft.brief;
  // 1 January 2024 was a Monday: a base to name months and weekdays from.
  const month = (n: number) =>
    new Date(2024, n - 1, 1).toLocaleDateString(lang, { month: "long" });
  const day = (code: string) =>
    new Date(
      2024,
      0,
      1 + ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].indexOf(code),
    ).toLocaleDateString(lang, { weekday: "long" });
  const facts: [string, string | null | undefined][] = brief
    ? [
        ["fit", brief.fit === "good" ? null : brief.fit_reason],
        [
          "contact",
          [brief.contact_name, brief.contact_email].filter(Boolean).join(", "),
        ],
        ["styles", brief.accepted_styles],
        ["season", brief.season_months?.map(month).join(" → ")],
        ["days", brief.concert_days.map(day).join(", ")],
        ["requested", brief.requested.map((r) => r.item).join(", ")],
        ["hookFact", brief.hook_fact],
      ]
    : [];
  const known = facts.filter(([, value]) => value);
  return (
    <>
      <ul className="draft-checks" aria-label={t("draftCheck.title")}>
        {draft.checks.map((check) => (
          <li
            key={check.code}
            className={
              check.ok ? "is-ok" : check.blocking ? "is-blocking" : "is-notice"
            }
          >
            {t(`draftCheck.${check.code}.${check.ok ? "ok" : "ko"}`, {
              detail: check.code === "source" ? "" : (check.detail ?? ""),
            })}
          </li>
        ))}
      </ul>
      {brief && known.length > 0 && (
        <details className="draft-brief" open>
          <summary>{t("brief.title")}</summary>
          <dl>
            {known.map(([key, value]) => (
              <div key={key}>
                <dt>{t(`brief.${key}`)}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {brief.booking_url && (
            <a href={brief.booking_url} target="_blank" rel="noreferrer">
              {t("brief.bookingPage")}
            </a>
          )}
        </details>
      )}
    </>
  );
}

export default function DraftPanel({
  venueId,
  contactEmail,
  hasOffer,
  savedOffer,
  onVenueChanged,
  onUnauthorized,
}: DraftPanelProps) {
  const { t, lang } = useI18n();
  const [drafts, setDrafts] = useState<EmailDraft[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [offer, setOffer] = useState<Offer | null>(savedOffer);
  // Why this venue may not suit us; the user decides whether to go on.
  const [warning, setWarning] = useState<string | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const mounted = useRef(true);

  const active = useMemo(
    () => drafts.find((d) => d.id === activeId) ?? null,
    [drafts, activeId],
  );
  const dirty =
    active !== null && (subject !== active.subject || body !== active.body);
  const incomplete =
    active !== null &&
    active.status === "draft" && // approving it accepted what was missing
    active.checks.some((c) => c.blocking && !c.ok);
  // The controls ran on the saved text, so only that text may leave.
  const locked = dirty || incomplete;
  const lockedReason = dirty
    ? t("draftPanel.saveFirst")
    : incomplete
      ? t("draftPanel.fixFirst")
      : undefined;

  function fail(err: unknown) {
    if (err instanceof UnauthorizedError) {
      onUnauthorized();
    } else {
      setError(err instanceof Error ? err.message : t("draftPanel.errorGeneric"));
    }
    setBusy(false);
  }

  function select(draft: EmailDraft) {
    setActiveId(draft.id);
    setSubject(draft.subject);
    setBody(draft.body);
    setError(null);
    setCopied(false);
  }

  useEffect(() => {
    let cancelled = false;
    fetchDrafts(venueId)
      .then((list) => {
        if (cancelled) return;
        setDrafts(list);
        if (list.length > 0) select(list[0]);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoading(false);
        fail(err);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [venueId]);

  // The band's usual terms, for a venue that has none of its own.
  useEffect(() => {
    if (!hasOffer || savedOffer) return;
    let cancelled = false;
    fetchBandProfile()
      .then((profile) => {
        if (!cancelled) setOffer((current) => current ?? profile.offer);
      })
      .catch(() => {
        // Drafting still works: the server falls back on the same terms.
      });
    return () => {
      cancelled = true;
    };
  }, [hasOffer, savedOffer]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /** Poll until the job settles; null when the sheet was closed meanwhile. */
  async function waitForDraft(started: DraftJob): Promise<DraftJob | null> {
    const giveUpAt = Date.now() + MAX_WAIT_MS;
    let failures = 0;
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      if (!mounted.current) return null;
      try {
        const job = await fetchDraftJob(started.job_id);
        if (!mounted.current) return null;
        failures = 0;
        if (job.status !== "running") return job;
        setProgress(job.note);
      } catch (err) {
        if (err instanceof UnauthorizedError || (failures += 1) >= 3) throw err;
      }
      if (Date.now() > giveUpAt) throw new Error(t("draftPanel.tooLong"));
    }
  }

  async function generate(force = false) {
    setBusy(true);
    setGenerating(true);
    setError(null);
    setWarning(null);
    setProgress(null);
    try {
      const terms = hasOffer ? offer : null;
      const job = await waitForDraft(await startDraft(venueId, terms, force));
      if (!job) return;
      if (job.status === "failed") {
        throw new Error(job.message ?? t("draftPanel.errorGeneric"));
      }
      if (job.status === "warned") {
        setWarning(job.message ?? "");
      } else if (job.draft) {
        const draft = job.draft;
        setDrafts((current) => [draft, ...current]);
        select(draft);
      }
      setBusy(false);
      onVenueChanged();
    } catch (err) {
      if (mounted.current) fail(err);
    } finally {
      if (mounted.current) setGenerating(false);
    }
  }

  async function save() {
    if (!active || !dirty) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await updateDraft(active.id, { subject, body });
      setDrafts((current) =>
        current.map((d) => (d.id === updated.id ? updated : d)),
      );
      setBusy(false);
    } catch (err) {
      fail(err);
    }
  }

  /** Approve; on an incomplete email, only once the user has confirmed. */
  function approve() {
    if (!active) return;
    if (incomplete) {
      const problems = active.checks
        .filter((c) => c.blocking && !c.ok)
        .map((c) => `- ${t(`draftCheck.${c.code}.ko`, { detail: c.detail ?? "" })}`)
        .join("\n");
      if (!window.confirm(t("draftPanel.approveAnyway", { problems }))) return;
    }
    setStatus("approved");
  }

  async function setStatus(status: DraftStatus) {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      // Persist any pending edits along with the status change.
      const updated = await updateDraft(active.id, {
        status,
        override: status === "approved" && incomplete,
        ...(dirty ? { subject, body } : {}),
      });
      setDrafts((current) =>
        current.map((d) => (d.id === updated.id ? updated : d)),
      );
      setBusy(false);
      // Approving or sending changes the venue's status: reload the board.
      if (status === "sent" || status === "approved") onVenueChanged();
    } catch (err) {
      fail(err);
    }
  }

  async function remove() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      await deleteDraft(active.id);
      const remaining = drafts.filter((d) => d.id !== active.id);
      setDrafts(remaining);
      if (remaining.length > 0) select(remaining[0]);
      else {
        setActiveId(null);
        setSubject("");
        setBody("");
      }
      setBusy(false);
    } catch (err) {
      fail(err);
    }
  }

  function openInEmail() {
    // A mailto: link hands the draft to whatever mail app/website the user has
    // set as their handler, recipient/subject/body prefilled. Nothing is sent
    // until they hit send there — they still "Mark sent" here afterwards.
    const params = new URLSearchParams({ subject, body });
    const to = contactEmail ? encodeURIComponent(contactEmail) : "";
    // URLSearchParams uses "+" for spaces; mail clients want %20.
    const query = params.toString().replace(/\+/g, "%20");
    window.location.href = `mailto:${to}?${query}`;
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(`${subject}\n\n${body}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError(t("draftPanel.copyError"));
    }
  }

  return (
    <section className="draft-panel" aria-label={t("draftPanel.ariaLabel")}>
      <h3 className="sheet-legend">{t("draftPanel.heading")}</h3>

      {loading ? (
        <p className="draft-empty">{t("draftPanel.loading")}</p>
      ) : (
        <>
          {drafts.length === 0 && (
            <p className="draft-empty">{t("draftPanel.emptyState")}</p>
          )}

          {drafts.length > 1 && (
            <div className="draft-tabs">
              {drafts.map((draft) => (
                <button
                  type="button"
                  key={draft.id}
                  className={`draft-tab${
                    draft.id === activeId ? " draft-tab--active" : ""
                  }`}
                  onClick={() => select(draft)}
                >
                  {formatCreated(draft.created_at)}
                  <span className={`draft-tab-status draft-status--${draft.status}`}>
                    {t(`draftStatus.${draft.status}`)}
                  </span>
                </button>
              ))}
            </div>
          )}

          {active && (
            <div className="draft-editor">
              <p className="draft-verify">{t("draftPanel.verifyNotice")}</p>
              <DraftReview draft={active} lang={lang} t={t} />
              {active.source && (
                <p className="draft-source">
                  {t("draftPanel.sourcePrefix")}{" "}
                  <a href={active.source} target="_blank" rel="noreferrer">
                    {t("draftPanel.sourceLink")}
                  </a>{" "}
                  {t("draftPanel.sourceSuffix")}
                </p>
              )}
              <label className="field field-wide">
                <span>{t("draftPanel.subjectLabel")}</span>
                <input
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                />
              </label>
              <label className="field field-wide">
                <span>{t("draftPanel.bodyLabel")}</span>
                <textarea
                  className="draft-body"
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  rows={18}
                />
              </label>

              <div className="draft-status-row">
                <span className="draft-status-label">
                  {t("draftPanel.statusLabel")} {t(`draftStatus.${active.status}`)}
                </span>
                {active.status !== "approved" && active.status !== "sent" && (
                  <button
                    type="button"
                    className="draft-approve"
                    disabled={busy || dirty}
                    title={lockedReason}
                    onClick={approve}
                  >
                    {t("draftPanel.markApproved")}
                  </button>
                )}
                {active.status !== "sent" && (
                  <button
                    type="button"
                    className="draft-btn"
                    disabled={busy || locked}
                    onClick={() => setStatus("sent")}
                    title={lockedReason ?? t("draftPanel.markSentTitle")}
                  >
                    {t("draftPanel.markSent")}
                  </button>
                )}
              </div>
              {lockedReason && <p className="draft-locked">{lockedReason}</p>}
            </div>
          )}

          {hasOffer && offer && (
            <div className="draft-offer">
              <h4 className="draft-offer-title">{t("offer.title")}</h4>
              <OfferFields value={offer} disabled={busy} onChange={setOffer} />
              <small className="field-hint">{t("offer.venueHint")}</small>
            </div>
          )}

          {warning !== null && (
            <div className="draft-warning" role="alert">
              <p>
                {t("draftPanel.poorFit")} {warning}
              </p>
              <button
                type="button"
                className="draft-btn"
                disabled={busy}
                onClick={() => generate(true)}
              >
                {t("draftPanel.draftAnyway")}
              </button>
            </div>
          )}

          {generating && (
            <p className="draft-source" role="status">
              {t("draftPanel.researching")}
              {progress && ` ${progress}`}
            </p>
          )}

          {error && <p className="sheet-error">{error}</p>}

          <div className="draft-actions">
            <button
              type="button"
              className="draft-generate"
              disabled={busy}
              onClick={() => generate()}
            >
              {generating
                ? t("draftPanel.generating")
                : busy
                  ? t("draftPanel.working")
                  : drafts.length === 0
                    ? t("draftPanel.draftEmail")
                    : t("draftPanel.draftAnother")}
            </button>
            {active && (
              <>
                <button
                  type="button"
                  className="draft-btn"
                  disabled={busy || !dirty}
                  onClick={save}
                >
                  {dirty ? t("draftPanel.saveChanges") : t("draftPanel.saved")}
                </button>
                <button
                  type="button"
                  className="draft-open-email"
                  disabled={busy || locked}
                  onClick={openInEmail}
                  title={
                    lockedReason ??
                    (contactEmail
                      ? t("draftPanel.openEmailTitleTo", { email: contactEmail })
                      : t("draftPanel.openEmailTitleNoContact"))
                  }
                >
                  {t("draftPanel.openInEmail")}
                </button>
                <button
                  type="button"
                  className="draft-btn"
                  disabled={busy || locked}
                  onClick={copy}
                  title={lockedReason ?? t("draftPanel.copyTitle")}
                >
                  {copied ? t("draftPanel.copied") : t("draftPanel.copy")}
                </button>
                <button
                  type="button"
                  className="draft-delete"
                  disabled={busy}
                  onClick={remove}
                >
                  {t("common.delete")}
                </button>
              </>
            )}
          </div>
        </>
      )}
    </section>
  );
}
