"""Build a festival-application email for a venue from the band's template.

The pitch prose comes from the band profile's editable template (or the
DEFAULT_TEMPLATE_* below when it has never been changed). Only two things
vary per venue and both are reviewed by a human before anything is sent (the
app never sends email itself):

1. the personalisation hook — one or two sentences naming a real artist from
   the venue's recent programming and the link to its spirit; and
2. the date line — when we would like to play.

The greeting, subject, and signature are filled deterministically from the
venue and the band profile. The personalisation is written by Claude when an
API key is configured — Claude web-searches the venue's recent programme to
name a real artist it has booked and returns the page that documents it — and
falls back to a clearly bracketed placeholder when there is no key or nothing
verifiable turns up. Either way it must be checked before sending.
"""

import logging
import re
import time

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
from app.models import BandProfile, Venue, VenueType
from app.voice import DEFAULT_VOICE, Voice, voice_of

logger = logging.getLogger(__name__)

# Drafting one hook is a single-venue lookup, so keep the whole web-search
# turn short — it runs inside the request, not as a background job.
DRAFT_MAX_SECONDS = 90.0

# The opening line is the one text a programmer reads first, and it costs a
# single call per draft, so it gets the stronger writer.
HOOK_MODEL = "claude-opus-5-6"

# The season we are booking; used for the subject and the default date line
# when the venue carries no more specific year. Bump when the season rolls over.
TARGET_SEASON_YEAR = 2027

# Francophone countries get the French template; everything else, English —
# those are the two versions of the pitch the band has approved.
FRENCH_COUNTRIES = {
    "france",
    "belgium",
    "belgique",
    "switzerland",
    "suisse",
    "luxembourg",
    "monaco",
}

# Country/role words that must never be mistaken for a contact's first name in
# the greeting (so "Programmation" or "Festival" falls back to the team form).
_NOT_A_FIRST_NAME = {
    "programmation",
    "programming",
    "direction",
    "booking",
    "contact",
    "festival",
    "equipe",
    "équipe",
    "team",
    "artistic",
    "artistique",
    "director",
    "directrice",
    "directeur",
    "info",
    "bureau",
    "office",
    "association",
}

# The default pitch body per language. The prose is the band's approved pitch;
# only the {tokens} are filled per venue and per profile. A band can override
# these from the Band profile panel (BandProfile.template_fr / template_en);
# these constants are the fallback and the "reset to default" text.
DEFAULT_TEMPLATE_FR = """\
Bonjour {greeting},

{personalisation}

On s'appelle {band_name}, on vient de Lausanne et ça fait dix ans qu'on joue \
ensemble. On propose une fusion entre jazz manouche et hard bop acoustique, \
avec une formation atypique (deux guitares manouches, clarinette et basse \
électrique) : un hommage à Coltrane, Lee Morgan et Django dans un son qui \
parle autant aux amateurs de manouche qu'au public jazz plus large.

Notre premier album, Mixology, est sorti en septembre 2026. Huit relectures \
acoustiques, du hard bop des années 60 aux compositions de Django, \
enregistrées dans notre studio R-26 à Lausanne. L'album est aussi un projet \
visuel : la peintre Tara Harris (Birmingham) a transposé chacun des huit \
morceaux en une toile originale, avec des liner notes du guitariste Rodrigue \
Vera Ortiz.

On aimerait beaucoup le défendre sur scène chez vous {date_line}.

Deux extraits de nos arrangements récents :
- {video1}
- {video2}

Vous trouverez tout le reste (album, toiles, photos, fiche technique) dans \
notre EPK : {epk}.

Je reste à dispo pour toute information complémentaire.

Musicalement,
{signature_name} pour {band_name}

{contact_block}"""

DEFAULT_TEMPLATE_EN = """\
Hello {greeting},

{personalisation}

We're {band_name}, from Lausanne, Switzerland, and we've been playing \
together for ten years. We offer a fusion of gypsy jazz and acoustic hard bop \
with an unconventional lineup (two manouche guitars, clarinet and electric \
bass): a tribute to Coltrane, Lee Morgan and Django, in a sound that \
resonates with manouche lovers and the broader jazz audience alike.

Our debut album, Mixology, came out in September 2026. Eight acoustic \
reinterpretations, from 1960s hard bop to Django's own compositions, recorded \
at our R-26 studio in Lausanne. The album is also a visual project: painter \
Tara Harris (Birmingham) translated each of the eight tracks into an original \
canvas, with liner notes by guitarist Rodrigue Vera Ortiz.

We'd love to bring it to your stage {date_line}.

Two excerpts of our recent arrangements :
- {video1}
- {video2}

Everything else (album, paintings, photos, tech rider) is in our EPK: {epk}.

Happy to share anything else you need.

Musically yours,
{signature_name} for {band_name}

{contact_block}"""

# Contact-block labels per language, built from the profile below.
_CONTACT_LABELS = {
    "fr": {"phone": "Tél", "email": "Mail"},
    "en": {"phone": "Phone", "email": "Mail"},
}

# Tokens a band may use when editing its template, surfaced in the panel help.
TEMPLATE_TOKENS = [
    "greeting",
    "personalisation",
    "date_line",
    "video1",
    "video2",
    "epk",
    "contact_block",
    "phone",
    "email",
    "instagram",
    "website",
    "band_name",
    "signature_name",
]

# Placeholders left in the body when the band profile has no link yet, so the
# gap is obvious in the draft rather than an empty bullet.
_PLACEHOLDERS = {
    "fr": {
        "video1": "[lien vidéo 1]",
        "video2": "[lien vidéo 2]",
        "epk": "[lien EPK]",
        "personalisation": (
            "[À COMPLÉTER : citez un vrai artiste de leur programmation "
            "(relecture ou hommage hard bop / Django moderne, groupe manouche, "
            "ou jeune formation mêlant acoustique et électrique).]"
        ),
    },
    "en": {
        "video1": "[video link 1]",
        "video2": "[video link 2]",
        "epk": "[EPK link]",
        "personalisation": (
            "[TO COMPLETE: name a real artist from their line-up (a hard bop or "
            "modern Django tribute or reworking, a gypsy jazz act, or a young "
            "band blending acoustic and electric).]"
        ),
    },
}

_HOOK_PROMPT = """\
About us, in our own words:
<about>
{about}
</about>

We are writing a booking email to the venue below for our {season} season. \
Write ONLY its opening line, in {language_name}: one or two sentences that show \
we know what they actually programme. The rest of the email introduces the \
band, so the text above is background for you: do not summarise it, and do not \
force a link between them and us.

Use web search to look at this venue's recent line-ups before choosing what to \
mention. Do not settle for the first result: compare what you find and keep \
what suits our instructions best.

Our instructions for this line, on what to mention and how to write it:
<instructions>
{tone}
</instructions>

Venue: {name}{place_clause} ({venue_type})
Reference artists we already know played here: {appearances}
Our research notes on the venue: {notes}

While you search, also collect the URLs of the venue's official programme / \
line-up pages for the two most recent past editions ({prev2} and {prev1}), \
when you actually come across them. Never construct a URL.

Rules, which take precedence over the instructions above:
- Name a real, checkable act or edition. Never invent one, and skip the \
reference artists if citing them would feel forced.
- If, after searching, you cannot verify anything suitable, do NOT guess: set \
"personalisation" to exactly "{placeholder}" and "source" to null.
- No greeting and no sign-off.

End your reply with ONLY a JSON object inside a ```json code fence, with these \
exact keys:
- "personalisation": the line, in {language_name} (string)
- "source": the URL of the page that documents the act or edition you cite, or null
- "program_links": an array of {{"year": YYYY, "url": "..."}} for the programme \
pages you found (empty array if none)
"""


class DraftingError(Exception):
    """Claude replied, but not with a usable personalisation line."""


def draft_language(country: str | None) -> str:
    """'fr' for francophone venues, 'en' otherwise."""
    if country and country.strip().lower() in FRENCH_COUNTRIES:
        return "fr"
    return "en"


def _edition_year(venue: Venue) -> int:
    """The 2027-or-later year to name for this venue, best effort.

    Prefer a future year already on the card (event dates, then deadline);
    fall back to the target season. A past year never appears in the pitch.
    """
    if venue.event_dates:
        years = [int(m) for m in re.findall(r"\b(20\d{2})\b", venue.event_dates)]
        future = [y for y in years if y >= TARGET_SEASON_YEAR]
        if future:
            return min(future)
    if venue.application_deadline and venue.application_deadline.year >= TARGET_SEASON_YEAR:
        # A deadline in year N usually opens the edition of that same year.
        return venue.application_deadline.year
    return TARGET_SEASON_YEAR


def _date_line(venue: Venue, language: str, year: int) -> str:
    """Where we would like to play — an edition for festivals, else the season."""
    if language == "fr":
        if venue.type == VenueType.festival:
            return f"lors de votre édition {year}"
        return f"en {year}"
    if venue.type == VenueType.festival:
        return f"for your {year} edition"
    return f"in {year}"


def _first_name(booking_contact: str | None) -> str | None:
    """Extract a plausible first name from the booking contact, or None."""
    if not booking_contact:
        return None
    # First alphabetic token before a comma/role; ignore role words.
    head = re.split(r"[,;(/]", booking_contact.strip())[0].strip()
    token = re.split(r"\s+", head)[0] if head else ""
    letters = re.sub(r"[^\w'’-]", "", token, flags=re.UNICODE)
    if len(letters) < 2 or letters.lower() in _NOT_A_FIRST_NAME:
        return None
    if not letters[0].isupper():
        return None
    return letters


def _greeting(venue: Venue, language: str) -> str:
    name = _first_name(venue.booking_contact)
    if name:
        return name
    if language == "fr":
        return f"l'équipe de {venue.name}"
    return f"the {venue.name} team"


def _contact_block(profile: BandProfile, language: str) -> str:
    """The signature's labelled contact lines, skipping fields left empty."""
    labels = _CONTACT_LABELS[language]
    lines = []
    if profile.phone and profile.phone.strip():
        lines.append(f"{labels['phone']} : {profile.phone.strip()}")
    if profile.email and profile.email.strip():
        lines.append(f"{labels['email']} : {profile.email.strip()}")
    if profile.instagram and profile.instagram.strip():
        lines.append(f"Instagram : {profile.instagram.strip()}")
    return "\n".join(lines)


_TOKEN_RE = re.compile(r"\{(\w+)\}")


def _render(template: str, values: dict[str, str]) -> str:
    """Fill {token} placeholders, leaving any unknown ones untouched so an
    edited template can never crash the draft."""
    return _TOKEN_RE.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def _appearances_text(venue: Venue, language: str) -> str:
    items = []
    for appearance in venue.artists:
        if appearance.year:
            items.append(f"{appearance.name} ({appearance.year})")
        else:
            items.append(appearance.name)
    if items:
        return ", ".join(items)
    return "aucun connu" if language == "fr" else "none on record"


def _ask_for_hook(
    client: anthropic.Anthropic, prompt: str, deadline: float, model: str
) -> anthropic.types.Message:
    messages: list = [{"role": "user", "content": prompt}]
    response = _create_message(client, messages, None, deadline, model=model)
    for _ in range(MAX_CONTINUATIONS):
        if response.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": response.content}]
        response = _create_message(client, messages, None, deadline, model=model)
    return response


def _research_personalisation(
    venue: Venue,
    language: str,
    api_key: str | None = None,
    voice: Voice = DEFAULT_VOICE,
) -> tuple[str, str | None, list[dict]]:
    """Web-search the venue's programme for the hook and its source.

    Returns (personalisation, source_url, program_links) — the links are the
    past editions' programme pages spotted along the way, for the venue's
    notes. Falls back to the bracketed placeholder (no source, no links)
    without a key, or if the search turns up nothing verifiable or errors —
    a hook problem must never sink the draft, since the rest is fixed.
    """
    placeholder = _PLACEHOLDERS[language]["personalisation"]
    key = api_key or anthropic_api_key()
    if not key:
        return placeholder, None, []
    place = ", ".join(part for part in (venue.city, venue.country) if part)
    prompt = _HOOK_PROMPT.format(
        about=voice.about,
        tone=voice.tone,
        season=TARGET_SEASON_YEAR,
        prev1=TARGET_SEASON_YEAR - 1,
        prev2=TARGET_SEASON_YEAR - 2,
        language_name="French" if language == "fr" else "English",
        name=venue.name,
        place_clause=f", {place}" if place else "",
        venue_type=venue.type.value,
        appearances=_appearances_text(venue, language),
        notes=(venue.research_notes or "none").strip(),
        placeholder=placeholder,
    )
    client = anthropic.Anthropic(
        api_key=key,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_retries=1,
    )
    deadline = time.monotonic() + DRAFT_MAX_SECONDS
    try:
        try:
            response = _ask_for_hook(client, prompt, deadline, HOOK_MODEL)
        except (
            anthropic.BadRequestError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as exc:
            # Not every account may use this model (it requires 30-day data
            # retention). Better a line from the research model than none.
            logger.warning("drafting: %s refused (%s), retrying", HOOK_MODEL, exc)
            response = _ask_for_hook(client, prompt, deadline, DISCOVERY_MODEL)
    except (DiscoveryError, anthropic.APIError) as exc:
        logger.warning("drafting: hook search failed (%s) — using placeholder", exc)
        return placeholder, None, []

    text = "".join(block.text for block in response.content if block.type == "text")
    data = _extract_json_object(text)
    raw_links = data.get("program_links") if isinstance(data, dict) else None
    links = [item for item in raw_links if isinstance(item, dict)][:4] if isinstance(raw_links, list) else []
    value = data.get("personalisation") if isinstance(data, dict) else None
    if not isinstance(value, str) or not value.strip():
        # A malformed reply must not sink the whole draft — the rest is fixed.
        logger.warning("drafting: no usable personalisation in reply %r", text[:200])
        return placeholder, None, links
    source = data.get("source") if isinstance(data, dict) else None
    if not (isinstance(source, str) and source.strip() and source.strip().lower() != "null"):
        source = None
    else:
        source = source.strip()[:500]
    return value.strip(), source, links


def build_draft(
    venue: Venue, profile: BandProfile, api_key: str | None = None
) -> tuple[str, str, str | None, list[dict]]:
    """Return (subject, body, source, program_links) for this venue's email.

    `source` is the page Claude used to ground the opening line, or None;
    `program_links` are past-edition programme pages for the venue's notes.
    """
    language = draft_language(venue.country)
    year = _edition_year(venue)
    fill = _PLACEHOLDERS[language]
    band_name = profile.band_name or "Gipsy Tonic"

    if language == "fr":
        subject = f"{band_name} : Candidature {venue.name} {year} (sortie d'album)"
        template = profile.template_fr or DEFAULT_TEMPLATE_FR
    else:
        subject = f"{band_name}: Application {venue.name} {year} (album release)"
        template = profile.template_en or DEFAULT_TEMPLATE_EN

    personalisation, source, program_links = _research_personalisation(
        venue, language, api_key, voice_of(profile)
    )
    values = {
        "greeting": _greeting(venue, language),
        "personalisation": personalisation,
        "date_line": _date_line(venue, language, year),
        "band_name": band_name,
        "signature_name": profile.signature_name or "Antony",
        "contact_block": _contact_block(profile, language),
        "phone": (profile.phone or "").strip(),
        "email": (profile.email or "").strip(),
        "instagram": (profile.instagram or "").strip(),
        "website": (profile.website or "").strip(),
        "video1": (profile.video1_url or fill["video1"]),
        "video2": (profile.video2_url or fill["video2"]),
        "epk": (profile.epk_url or fill["epk"]),
    }
    body = _render(template, values)
    return subject[:300], body, source, program_links
