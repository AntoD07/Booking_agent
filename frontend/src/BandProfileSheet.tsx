import { FormEvent, useEffect, useState } from "react";
import { UnauthorizedError, fetchBandProfile, updateBandProfile } from "./api";
import { useT } from "./i18n";
import OfferFields, { EMPTY_OFFER } from "./OfferFields";
import type { Offer, PresentationKey } from "./types";
import "./VenueSheet.css";
import "./DraftPanel.css";

interface BandProfileSheetProps {
  onClose: () => void;
  onUnauthorized: () => void;
}

interface FormState {
  band_name: string;
  signature_name: string;
  phone: string;
  email: string;
  website: string;
  instagram: string;
  live_video_url: string;
  live_video_title: string;
  video1_url: string;
  video1_title: string;
  video2_url: string;
  video2_title: string;
  epk_url: string;
}

const EMPTY_FORM: FormState = {
  band_name: "",
  signature_name: "",
  phone: "",
  email: "",
  website: "",
  instagram: "",
  live_video_url: "",
  live_video_title: "",
  video1_url: "",
  video1_title: "",
  video2_url: "",
  video2_title: "",
  epk_url: "",
};

/** Texts that follow a server-side default until the band changes them. */
const PRESENTATION_KEYS: PresentationKey[] = [
  "modern_fr",
  "manouche_fr",
  "modern_en",
  "manouche_en",
];
type TextKey = "about" | "tone" | PresentationKey;
type Texts = Record<TextKey, string>;

const EMPTY_TEXTS: Texts = {
  about: "",
  tone: "",
  modern_fr: "",
  manouche_fr: "",
  modern_en: "",
  manouche_en: "",
};

interface DefaultedTextProps {
  id: string;
  label: string;
  hint?: string;
  resetLabel: string;
  rows: number;
  maxLength?: number;
  value: string;
  fallback: string;
  onChange: (value: string) => void;
}

/** A long text with its default one click away. The reset button stays outside
 * the <label>: inside, clicking the label's own words would trigger it. */
function DefaultedText({
  id,
  label,
  hint,
  resetLabel,
  rows,
  maxLength,
  value,
  fallback,
  onChange,
}: DefaultedTextProps) {
  return (
    <div className="field field-wide band-text">
      <div className="band-template-head">
        <label htmlFor={id}>{label}</label>
        <button
          type="button"
          className="band-template-reset"
          onClick={() => onChange(fallback)}
          disabled={value.trim() === fallback.trim()}
        >
          {resetLabel}
        </button>
      </div>
      {hint && (
        <small className="field-hint" id={`${id}-hint`}>
          {hint}
        </small>
      )}
      <textarea
        id={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        rows={rows}
        maxLength={maxLength}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

function parseMembers(text: string): string[] {
  return text
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean);
}

export default function BandProfileSheet({
  onClose,
  onUnauthorized,
}: BandProfileSheetProps) {
  const t = useT();
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  // The editable long texts, and their current defaults for "reset".
  const [texts, setTexts] = useState<Texts>(EMPTY_TEXTS);
  const [defaults, setDefaults] = useState<Texts>(EMPTY_TEXTS);
  const [offer, setOffer] = useState<Offer>(EMPTY_OFFER);
  const [model, setModel] = useState("");
  const [models, setModels] = useState<string[]>([]);
  // Members edited as a comma-separated line; parsed to a list on save.
  const [membersText, setMembersText] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  function fail(err: unknown) {
    if (err instanceof UnauthorizedError) onUnauthorized();
    else setError(err instanceof Error ? err.message : t("bandProfile.errorFallback"));
    setBusy(false);
  }

  useEffect(() => {
    let cancelled = false;
    fetchBandProfile()
      .then((profile) => {
        if (cancelled) return;
        setForm({
          band_name: profile.band_name ?? "",
          signature_name: profile.signature_name ?? "",
          phone: profile.phone ?? "",
          email: profile.email ?? "",
          website: profile.website ?? "",
          instagram: profile.instagram ?? "",
          live_video_url: profile.live_video_url ?? "",
          live_video_title: profile.live_video_title ?? "",
          video1_url: profile.video1_url ?? "",
          video1_title: profile.video1_title ?? "",
          video2_url: profile.video2_url ?? "",
          video2_title: profile.video2_title ?? "",
          epk_url: profile.epk_url ?? "",
        });
        const base: Texts = {
          about: profile.default_about,
          tone: profile.default_tone,
          ...profile.default_presentations,
        };
        setDefaults(base);
        // Show the band's own text, or the default when it still tracks it.
        setTexts({
          ...base,
          ...profile.presentations,
          about: profile.about ?? base.about,
          tone: profile.tone ?? base.tone,
        });
        setOffer(profile.offer);
        setModel(profile.pitch_model);
        setModels(profile.pitch_models);
        setMembersText((profile.members ?? []).join(", "));
        setLoading(false);
      })
      .catch((err) => {
        if (!cancelled) {
          setLoading(false);
          fail(err);
        }
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function set<K extends keyof FormState>(field: K, value: string) {
    setForm((current) => ({ ...current, [field]: value }));
    setSaved(false);
  }

  /** The props a DefaultedText needs to edit one of the long texts. */
  function textProps(key: TextKey) {
    return {
      id: `band-${key}`,
      value: texts[key],
      fallback: defaults[key],
      resetLabel: t("bandProfile.resetDefault"),
      onChange: (value: string) => {
        setTexts((current) => ({ ...current, [key]: value }));
        setSaved(false);
      },
    };
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const text = (value: string) => value.trim() || null;
    // Store null (track the default) when a text is unchanged from it.
    const ownText = (key: TextKey) =>
      texts[key].trim() === defaults[key].trim() ? null : texts[key];
    try {
      await updateBandProfile({
        band_name: form.band_name.trim(),
        signature_name: form.signature_name.trim(),
        phone: text(form.phone),
        email: text(form.email),
        website: text(form.website),
        instagram: text(form.instagram),
        live_video_url: text(form.live_video_url),
        live_video_title: text(form.live_video_title),
        video1_url: text(form.video1_url),
        video2_url: text(form.video2_url),
        epk_url: text(form.epk_url),
        about: ownText("about"),
        tone: ownText("tone"),
        presentations: Object.fromEntries(
          PRESENTATION_KEYS.map((key) => [key, ownText(key) ?? ""]),
        ),
        video1_title: text(form.video1_title),
        video2_title: text(form.video2_title),
        offer,
        pitch_model: model,
        members: parseMembers(membersText),
      });
      setBusy(false);
      setSaved(true);
    } catch (err) {
      fail(err);
    }
  }

  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <section
        className="sheet"
        role="dialog"
        aria-modal="true"
        aria-label={t("bandProfile.ariaLabel")}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="sheet-header">
          <div>
            <p className="sheet-overline">{t("bandProfile.overline")}</p>
            <h2 className="sheet-title">{t("bandProfile.title")}</h2>
          </div>
          <button type="button" className="sheet-close" onClick={onClose}>
            {t("common.close")}
          </button>
        </header>

        {loading ? (
          <p className="sheet-error" style={{ color: "var(--ink-soft)" }}>
            {t("bandProfile.loading")}
          </p>
        ) : (
          <form className="sheet-form" onSubmit={submit}>
            <p className="draft-verify" style={{ margin: "0 0 0.5rem" }}>
              {t("bandProfile.intro")}
            </p>
            <fieldset className="sheet-section">
              <legend className="sheet-legend">
                {t("bandProfile.signatureLegend")}
              </legend>
              <div className="sheet-grid">
                <label className="field">
                  <span>{t("bandProfile.bandName")}</span>
                  <input
                    value={form.band_name}
                    onChange={(e) => set("band_name", e.target.value)}
                    required
                  />
                </label>
                <label className="field">
                  <span>{t("bandProfile.signedBy")}</span>
                  <input
                    value={form.signature_name}
                    onChange={(e) => set("signature_name", e.target.value)}
                    required
                  />
                </label>
                <label className="field">
                  <span>{t("bandProfile.phone")}</span>
                  <input
                    value={form.phone}
                    onChange={(e) => set("phone", e.target.value)}
                  />
                </label>
                <label className="field">
                  <span>{t("bandProfile.email")}</span>
                  <input
                    value={form.email}
                    onChange={(e) => set("email", e.target.value)}
                    inputMode="email"
                  />
                </label>
                <label className="field">
                  <span>{t("bandProfile.instagram")}</span>
                  <input
                    value={form.instagram}
                    onChange={(e) => set("instagram", e.target.value)}
                    placeholder="@…"
                  />
                </label>
                <label className="field">
                  <span>{t("bandProfile.website")}</span>
                  <input
                    value={form.website}
                    onChange={(e) => set("website", e.target.value)}
                    inputMode="url"
                  />
                </label>
              </div>
            </fieldset>

            <fieldset className="sheet-section">
              <legend className="sheet-legend">{t("bandProfile.membersLegend")}</legend>
              <div className="sheet-grid">
                <label className="field field-wide">
                  <span>{t("bandProfile.members")}</span>
                  <input
                    value={membersText}
                    onChange={(e) => {
                      setMembersText(e.target.value);
                      setSaved(false);
                    }}
                    placeholder={t("bandProfile.membersPlaceholder")}
                  />
                  <small className="field-hint">{t("bandProfile.membersHint")}</small>
                </label>
              </div>
            </fieldset>

            <fieldset className="sheet-section">
              <legend className="sheet-legend">{t("bandProfile.linksLegend")}</legend>
              <div className="sheet-grid">
                <label className="field field-wide">
                  <span>{t("bandProfile.video1Title")}</span>
                  <input
                    value={form.video1_title}
                    maxLength={200}
                    onChange={(e) => set("video1_title", e.target.value)}
                  />
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.video1")}</span>
                  <input
                    value={form.video1_url}
                    onChange={(e) => set("video1_url", e.target.value)}
                    inputMode="url"
                    placeholder="https://…"
                  />
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.video2Title")}</span>
                  <input
                    value={form.video2_title}
                    maxLength={200}
                    onChange={(e) => set("video2_title", e.target.value)}
                  />
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.video2")}</span>
                  <input
                    value={form.video2_url}
                    onChange={(e) => set("video2_url", e.target.value)}
                    inputMode="url"
                    placeholder="https://…"
                  />
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.liveTitle")}</span>
                  <input
                    value={form.live_video_title}
                    maxLength={200}
                    onChange={(e) => set("live_video_title", e.target.value)}
                  />
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.liveVideo")}</span>
                  <input
                    value={form.live_video_url}
                    maxLength={500}
                    onChange={(e) => set("live_video_url", e.target.value)}
                    inputMode="url"
                    placeholder="https://…"
                  />
                  <small className="field-hint">{t("bandProfile.liveHint")}</small>
                </label>
                <label className="field field-wide">
                  <span>{t("bandProfile.epkLink")}</span>
                  <input
                    value={form.epk_url}
                    onChange={(e) => set("epk_url", e.target.value)}
                    inputMode="url"
                    placeholder="https://…"
                  />
                </label>
              </div>
            </fieldset>

            <fieldset className="sheet-section">
              <legend className="sheet-legend">{t("bandProfile.voiceLegend")}</legend>
              <DefaultedText
                {...textProps("about")}
                label={t("bandProfile.about")}
                hint={t("bandProfile.aboutHint")}
                rows={12}
                maxLength={5000}
              />
              <DefaultedText
                {...textProps("tone")}
                label={t("bandProfile.tone")}
                hint={t("bandProfile.toneHint")}
                rows={18}
                maxLength={10000}
              />
              <label className="field band-text">
                <span>{t("bandProfile.model")}</span>
                <select
                  value={model}
                  onChange={(e) => {
                    setModel(e.target.value);
                    setSaved(false);
                  }}
                >
                  {models.map((id) => (
                    <option key={id} value={id}>
                      {t(`model.${id}`)}
                    </option>
                  ))}
                </select>
                <small className="field-hint">{t("bandProfile.modelHint")}</small>
              </label>
            </fieldset>

            <fieldset className="sheet-section">
              <legend className="sheet-legend">{t("offer.title")}</legend>
              <OfferFields
                value={offer}
                onChange={(next) => {
                  setOffer(next);
                  setSaved(false);
                }}
              />
              <small className="field-hint">{t("offer.profileHint")}</small>
            </fieldset>

            <fieldset className="sheet-section">
              <legend className="sheet-legend">
                {t("bandProfile.templateLegend")}
              </legend>
              <p className="draft-source" style={{ margin: "0 0 0.6rem" }}>
                {t("bandProfile.templateHint")}
              </p>
              {PRESENTATION_KEYS.map((key) => (
                <DefaultedText
                  key={key}
                  {...textProps(key)}
                  label={t(`bandProfile.${key}`)}
                  rows={8}
                  maxLength={2000}
                />
              ))}
            </fieldset>

            {error && <p className="sheet-error">{error}</p>}

            <div className="sheet-actions">
              <button type="submit" className="sheet-save" disabled={busy}>
                {busy
                  ? t("common.saving")
                  : saved
                    ? t("bandProfile.saved")
                    : t("bandProfile.saveProfile")}
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}
