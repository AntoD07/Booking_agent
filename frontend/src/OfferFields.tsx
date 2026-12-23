import { useI18n } from "./i18n";
import type { Offer } from "./types";

export const EMPTY_OFFER: Offer = {
  period_start: null,
  period_end: null,
  fee_min: null,
  fee_max: null,
  currency: "EUR",
};

const CURRENCIES: Offer["currency"][] = ["EUR", "CHF", "GBP"];
const MONTHS_AHEAD = 24;

/** The coming months as "YYYY-MM", plus a saved one outside that window. */
function monthOptions(saved: string | null): string[] {
  const now = new Date();
  const months = Array.from({ length: MONTHS_AHEAD }, (_, i) => {
    const month = new Date(now.getFullYear(), now.getMonth() + i, 1);
    return `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, "0")}`;
  });
  return saved && !months.includes(saved) ? [saved, ...months] : months;
}

function parseFee(text: string): number | null {
  const value = Math.round(Number(text));
  return Number.isFinite(value) && value > 0 ? Math.min(value, 1_000_000) : null;
}

interface OfferFieldsProps {
  value: Offer;
  disabled?: boolean;
  onChange: (offer: Offer) => void;
}

/** Period and fee range we propose to a venue that books all year. */
export default function OfferFields({ value, disabled, onChange }: OfferFieldsProps) {
  const { t, lang } = useI18n();
  const month = (key: "period_start" | "period_end", label: string) => (
    <label className="field">
      <span>{label}</span>
      <select
        value={value[key] ?? ""}
        disabled={disabled}
        onChange={(e) => onChange({ ...value, [key]: e.target.value || null })}
      >
        <option value="">—</option>
        {monthOptions(value[key]).map((option) => (
          <option key={option} value={option}>
            {new Date(`${option}-01T12:00:00`).toLocaleDateString(lang, {
              month: "long",
              year: "numeric",
            })}
          </option>
        ))}
      </select>
    </label>
  );
  const fee = (key: "fee_min" | "fee_max", label: string) => (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        min={1}
        inputMode="numeric"
        value={value[key] ?? ""}
        disabled={disabled}
        onChange={(e) => onChange({ ...value, [key]: parseFee(e.target.value) })}
      />
    </label>
  );
  return (
    <div className="offer-fields">
      {month("period_start", t("offer.from"))}
      {month("period_end", t("offer.to"))}
      {fee("fee_min", t("offer.feeMin"))}
      {fee("fee_max", t("offer.feeMax"))}
      <label className="field">
        <span>{t("offer.currency")}</span>
        <select
          value={value.currency}
          disabled={disabled}
          onChange={(e) =>
            onChange({ ...value, currency: e.target.value as Offer["currency"] })
          }
        >
          {CURRENCIES.map((currency) => (
            <option key={currency}>{currency}</option>
          ))}
        </select>
      </label>
    </div>
  );
}
