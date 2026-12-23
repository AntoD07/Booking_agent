"""Research one venue before pitching it.

Claude reads the venue's booking page and recent programme, following the
band's own master prompt, and returns a "brief": what the venue asks for, how
well we suit it, and an opening line with its source. The instructions the
band can edit are only part of the prompt; the reply format is added here, and
everything that comes back is checked field by field, so neither an edited
prompt nor an odd reply can break drafting. A fact whose page Claude did not
really open or find is thrown away.
"""

import logging
import re
import time
from typing import Callable

import anthropic

from app.config import anthropic_api_key
from app.discovery import (
    DISCOVERY_MODEL,
    MAX_CONTINUATIONS,
    REQUEST_TIMEOUT_SECONDS,
    DiscoveryError,
    _create_message,
    _extract_json_object,
)
from app.models import Venue, VenueType
from app.voice import Voice

logger = logging.getLogger(__name__)

BRIEF_MAX_SECONDS = 300.0
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")

_PROMPT = """\
About us, in our own words:
<about>
{about}
</about>

We are preparing a booking email to this {kind}. The email itself is assembled \
by our software: opening line, introduction, {videos}, press kit link, the period we propose{fee}, and our name, phone and \
email. You research the place and write ONLY the opening line, in {language}.

Our instructions:
<instructions>
{instructions}
</instructions>

Right after your line, the email introduces us like this, so do not repeat it:
<introduction>
{introduction}
</introduction>

The place:
- Name: {name}{place}
- Website: {website}
- Known contact: {contact}
- Reference artists we already know played here: {appearances}
- Our research notes: {notes}

Whatever the instructions above say:
- Never invent a concert, a date, an artist, a rule of the venue, or something \
we have in common. Never say where we have played.
- Only cite a page you actually found or opened during this research. Never \
construct a URL.
- When something is unknown, use null or an empty list.

End your reply with ONLY a JSON object inside a ```json code fence, with these \
exact keys:
- "fit": "good", "doubtful" or "poor": how our music suits what they programme
- "fit_reason": one short sentence in {language}
- "style": "modern_jazz", "manouche_swing" (gypsy jazz or swing) or "other"
- "visual_arts": true only if the place clearly also shows visual art
- "booking_url": the page where they say how to propose a concert, or null
- "contact_name", "contact_email": who to write to, as published there, or null
- "accepted_styles": what they say they programme, a few words in {language}, or null
- "season_months": [first, last] concert months as numbers, e.g. [9, 5], or null
- "concert_days": days they book bands, from "mon" to "sun", or []
- "event_month": for a festival, the month it starts as a number, else null
- "requested": what they ask bands to send, as [{{"item": "...", "in_email": \
true or false}}], items in {language}. "in_email" is true only if the email \
described above already contains exactly that
- "hook": the opening line, or null when no sincere, verified link exists
- "hook_fact": the fact it cites, in a few words, or null
- "hook_source": the URL of the page that documents that fact, or null
- "program_links": [{{"year": YYYY, "url": "..."}}] for programme pages found
"""


def empty_brief() -> dict:
    """A brief when no research could run: nothing known, nothing claimed."""
    return clean_brief({}, set())


def _text(value, limit: int = 300) -> str | None:
    if not isinstance(value, str) or value.strip().lower() in {"", "null", "none"}:
        return None
    return value.strip()[:limit]


def _month(value) -> int | None:
    is_month = isinstance(value, int) and not isinstance(value, bool)
    return value if is_month and 1 <= value <= 12 else None


def _choice(value, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _same_page(url: str) -> str:
    url = re.sub(r"^https?://(www\.)?", "", url.strip().lower())
    return url.split("#")[0].rstrip("/")


def clean_brief(data: dict, seen_urls: set[str]) -> dict:
    """Keep only what is well formed and, for facts, backed by a seen page."""
    seen = {_same_page(url) for url in seen_urls}

    def seen_url(value) -> str | None:
        url = _text(value, 500)
        return url if url and _same_page(url) in seen else None

    booking_url = seen_url(data.get("booking_url"))
    email = _text(data.get("contact_email"), 200)
    season = data.get("season_months")
    months = [_month(m) for m in season] if isinstance(season, list) else []
    days = data.get("concert_days")
    asked = data.get("requested")
    requested = [
        {"item": _text(item["item"], 80), "in_email": item.get("in_email") is True}
        for item in (asked if isinstance(asked, list) else [])
        if isinstance(item, dict) and _text(item.get("item"))
    ][:6]
    source = seen_url(data.get("hook_source"))
    hook = _text(data.get("hook"), 600)
    links = data.get("program_links")
    return {
        "fit": _choice(data.get("fit"), ("good", "doubtful", "poor"), "good"),
        "fit_reason": _text(data.get("fit_reason")),
        "style": _choice(
            data.get("style"), ("modern_jazz", "manouche_swing", "other"), "other"
        ),
        "visual_arts": data.get("visual_arts") is True,
        "booking_url": booking_url,
        # What the venue asks for only counts with the page that says so.
        "contact_name": _text(data.get("contact_name"), 120) if booking_url else None,
        "contact_email": (
            email if booking_url and email and _EMAIL.match(email) else None
        ),
        "accepted_styles": _text(data.get("accepted_styles")) if booking_url else None,
        "season_months": (
            months if booking_url and len(months) == 2 and all(months) else None
        ),
        "concert_days": (
            [d for d in DAYS if d in days]
            if booking_url and isinstance(days, list)
            else []
        ),
        "event_month": _month(data.get("event_month")),
        "requested": requested if booking_url else [],
        # No page, no opening line: the email then starts with who we are.
        "hook": hook if source else None,
        "hook_fact": _text(data.get("hook_fact")) if hook and source else None,
        "hook_source": source if hook else None,
        "program_links": [
            link
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict) and seen_url(link.get("url"))
        ][:4],
    }


def _urls_seen(content) -> set[str]:
    """Pages that web search returned or web fetch opened in a reply."""
    urls: set[str] = set()
    for block in content:
        if getattr(block, "type", None) not in {
            "web_search_tool_result",
            "web_fetch_tool_result",
        }:
            continue
        result = getattr(block, "content", None)
        # A failed call carries an error object, which has no url.
        for item in result if isinstance(result, list) else [result]:
            url = getattr(item, "url", None)
            if isinstance(url, str):
                urls.add(url)
    return urls


def _appearances(venue: Venue) -> str:
    names = [
        f"{link.name} ({link.year})" if link.year else link.name
        for link in venue.artists
    ]
    return ", ".join(names) or "none on record"


def _ask(
    client: anthropic.Anthropic,
    prompt: str,
    model: str,
    progress: Callable[[str], None] | None,
) -> dict:
    deadline = time.monotonic() + BRIEF_MAX_SECONDS
    messages: list = [{"role": "user", "content": prompt}]
    seen: set[str] = set()
    for _ in range(MAX_CONTINUATIONS + 1):
        response = _create_message(
            client, messages, progress, deadline, model=model, read_pages=True
        )
        seen |= _urls_seen(response.content)
        if response.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": response.content}]
    text = "".join(b.text for b in response.content if b.type == "text")
    data = _extract_json_object(text)
    if not isinstance(data, dict):
        raise DiscoveryError("Claude's reply did not contain the research")
    return clean_brief(data, seen)


def research_brief(
    venue: Venue,
    language: str,
    voice: Voice,
    model: str,
    introduction: str,
    has_live_video: bool = False,
    with_fee: bool = False,
    api_key: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Research the venue. Raises DiscoveryError or anthropic.APIError."""
    key = api_key or anthropic_api_key()
    if not key:
        return empty_brief()
    place = ", ".join(part for part in (venue.city, venue.country) if part)
    prompt = _PROMPT.format(
        about=voice.about,
        instructions=voice.tone,
        introduction=introduction,
        kind="festival" if venue.type == VenueType.festival else "concert venue",
        videos=(
            "a live video and our album teaser"
            if has_live_video
            else "two videos filmed in our studio (no live video)"
        ),
        fee=" and an indicative fee" if with_fee else "",
        language="French" if language == "fr" else "English",
        name=venue.name,
        place=f", {place}" if place else "",
        website=venue.website or "unknown",
        contact=venue.contact_email or venue.booking_contact or "unknown",
        appearances=_appearances(venue),
        notes=(venue.research_notes or "none").strip(),
    )
    client = anthropic.Anthropic(
        api_key=key, timeout=REQUEST_TIMEOUT_SECONDS, max_retries=1
    )
    try:
        return _ask(client, prompt, model, progress)
    except (
        anthropic.BadRequestError,
        anthropic.PermissionDeniedError,
        anthropic.NotFoundError,
    ) as exc:
        if model == DISCOVERY_MODEL:
            raise
        # Not every account may use every model (some need data retention).
        logger.warning("brief: %s refused (%s), retrying", model, exc)
        return _ask(client, prompt, DISCOVERY_MODEL, progress)
