"""What we propose to a venue that books all year: a period and a fee range.

Kept as months and numbers rather than free text, so the same setting reads
correctly in a French and in an English email.
"""

from datetime import date

from app.schemas import Offer

_MONTHS = {
    "fr": (
        "janvier février mars avril mai juin juillet août septembre octobre "
        "novembre décembre"
    ).split(),
    "en": (
        "January February March April May June July August September October "
        "November December"
    ).split(),
}
_SYMBOLS = {"EUR": "€", "GBP": "£"}


def period_text(offer: Offer, language: str) -> str | None:
    """E.g. "entre mars et juin 2027", ready to follow "chez vous"."""

    def month(value: str, with_year: bool = True) -> str:
        name = _MONTHS[language][int(value[5:7]) - 1]
        return f"{name} {value[:4]}" if with_year else name

    start, end = offer.period_start, offer.period_end
    french = language == "fr"
    if start and end:
        if start == end:
            return f"en {month(start)}" if french else f"in {month(start)}"
        first = month(start, with_year=start[:4] != end[:4])
        if french:
            return f"entre {first} et {month(end)}"
        return f"between {first} and {month(end)}"
    if start:
        if not french:
            return f"from {month(start)}"
        elided = month(start)[0] in "aeiou"
        return f"à partir d{chr(39) if elided else 'e '}{month(start)}"
    if end:
        return f"jusqu'en {month(end)}" if french else f"until {month(end)}"
    return None


def fee_text(offer: Offer, language: str) -> str | None:
    """E.g. "800 à 1 200 €" or "€800 to €1,200"."""

    def amount(value: int) -> str:
        if language == "fr":
            # Non-breaking space, so a figure never splits across two lines.
            return f"{value:,}".replace(",", "\u00a0")
        symbol = _SYMBOLS.get(offer.currency, f"{offer.currency}\u00a0")
        return f"{symbol}{value:,}"

    low, high = offer.fee_min, offer.fee_max
    french = language == "fr"
    if low and high:
        joiner = " à " if french else " to "
        text = amount(low) if low == high else amount(low) + joiner + amount(high)
    elif low:
        text = ("à partir de " if french else "from ") + amount(low)
    elif high:
        text = ("jusqu'à " if french else "up to ") + amount(high)
    else:
        return None
    if french:
        text += f"\u00a0{_SYMBOLS.get(offer.currency, offer.currency)}"
    return text


def _index(month: str) -> int:
    """Months since year 0, so periods can be compared and shifted."""
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def _month(index: int) -> str:
    return f"{index // 12}-{index % 12 + 1:02d}"


def realistic_period(
    offer: Offer, today: date, season: tuple[int, int] | None = None
) -> Offer:
    """The offer with a period this venue could really give us.

    `season` is the venue's first and last concert month; it defaults to
    September to June. A past or missing period becomes three to six months
    from now, and any period is cut down to the part inside the season.
    """
    first, last = season or (9, 6)

    def in_season(index: int) -> bool:
        month = index % 12 + 1
        if first <= last:
            return first <= month <= last
        return month >= first or month <= last

    now = _index(today.isoformat())
    asked_start = _index(offer.period_start) if offer.period_start else None
    asked_end = _index(offer.period_end) if offer.period_end else None
    if asked_start is None and asked_end is None:
        start, end = now + 3, now + 6
    else:
        start = asked_start if asked_start is not None else now + 2
        end = asked_end if asked_end is not None else start + 3
        start = max(start, now + 1)
        if end < start:
            start, end = now + 3, now + 6
    # Move on to the next month with concerts, then stop at the season's end.
    skipped = 0
    while not in_season(start) and skipped < 12:
        start, skipped = start + 1, skipped + 1
    if skipped and end <= start:
        end = start + 2
    run = start
    while run < end and in_season(run + 1):
        run += 1
    return offer.model_copy(
        update={"period_start": _month(start), "period_end": _month(run)}
    )
