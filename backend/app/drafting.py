"""Assemble the pitch email for a venue.

Claude only researches the venue and writes the opening line (see app.brief).
Everything else is put together here, always in the same order: opening line,
who we are, two videos at most, press kit, fee (venues only), one question, and
the signature. Anything missing shows as a [CHAMP À COMPLÉTER], which the
checks in app.draft_checks refuse to let through. The app never sends email.
"""

import re
from datetime import date

from app.draft_checks import STUDIO_MENTIONS
from app.links import clean_url
from app.models import BandProfile, Venue, VenueType
from app.offer import fee_text, period_text, realistic_period
from app.schemas import Offer
from app.voice import is_gipsy_tonic

# The first season we are booking; no earlier edition is ever asked for.
TARGET_SEASON_YEAR = 2027
# Festivals starting sooner than this have closed their programme.
FESTIVAL_NOTICE_MONTHS = 6
DEFAULT_PITCH_MODEL = "claude-opus-5-6"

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

# How we introduce ourselves, by the venue's kind of jazz: hard bop first for a
# modern jazz place, Django first for a gypsy jazz or swing one.
_GIPSY_TONIC_PRESENTATIONS = {
    "modern_fr": """\
Nous sommes Gipsy Tonic, un quartet de Lausanne qui joue ensemble depuis dix ans : deux guitares manouches, une clarinette et une basse électrique. Nous réarrangeons Coltrane et Lee Morgan pour cette formation, et nous jouons Django avec la même liberté.

Notre premier album, Mixology, est sorti en septembre 2026 : huit titres, entre hard bop et jazz manouche.""",
    "manouche_fr": """\
Nous sommes Gipsy Tonic, un quartet de Lausanne qui joue ensemble depuis dix ans : deux guitares manouches, une clarinette et une basse électrique. Django et le jazz manouche sont notre point de départ. Nous y ajoutons nos arrangements de Coltrane et de Lee Morgan.

Notre premier album, Mixology, est sorti en septembre 2026 : huit titres, entre jazz manouche et hard bop.""",
    "modern_en": """\
We are Gipsy Tonic, a quartet from Lausanne, Switzerland, playing together for ten years: two gypsy guitars, clarinet and electric bass. We rearrange Coltrane and Lee Morgan for this line-up, and play Django with the same freedom.

Our first album, Mixology, came out in September 2026: eight tracks between hard bop and gypsy jazz.""",
    "manouche_en": """\
We are Gipsy Tonic, a quartet from Lausanne, Switzerland, playing together for ten years: two gypsy guitars, clarinet and electric bass. Django and gypsy jazz are where we start from. We add our own arrangements of Coltrane and Lee Morgan.

Our first album, Mixology, came out in September 2026: eight tracks between gypsy jazz and hard bop.""",
}
_PAINTINGS = {
    "fr": "La peintre Tara Harris a créé une toile pour chacun des huit titres.",
    "en": "Painter Tara Harris made a canvas for each of the eight tracks.",
}

_WORDS = {
    "fr": {
        "gap": "CHAMP À COMPLÉTER : ",
        "hello": "Bonjour",
        "videos": "Deux vidéos :",
        "video": "Une vidéo :",
        "studio": f" ({STUDIO_MENTIONS['fr']})",
        "teaser": "Teaser de l'album",
        "epk": "Notre dossier de presse : ",
        "fee": "Notre cachet, à titre indicatif : ",
        "bye": "Bien cordialement,",
        "colon": " : ",
        "days": "un lundi,un mardi,un mercredi,un jeudi,un vendredi,un samedi,un dimanche",
        "or": " ou ",
    },
    "en": {
        "gap": "TO COMPLETE: ",
        "hello": "Hello",
        "videos": "Two videos:",
        "video": "One video:",
        "studio": f" ({STUDIO_MENTIONS['en']})",
        "teaser": "Album teaser",
        "epk": "Our press kit: ",
        "fee": "Our fee, as a guide: ",
        "bye": "Kind regards,",
        "colon": ": ",
        "days": "a Monday,a Tuesday,a Wednesday,a Thursday,a Friday,a Saturday,a Sunday",
        "or": " or ",
    },
}
_DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# Month names as they appear in our event dates (French, English, German,
# Spanish, Italian), by their first letters.
_MONTH_STEMS = [
    ("jan", "ene", "gen"),
    ("feb", "fév", "fev"),
    ("mar", "mär"),
    ("apr", "avr", "abr"),
    ("may", "mai", "mag"),
    ("june", "juin", "jun", "giu"),
    ("july", "juil", "jul", "lug"),
    ("aug", "aoû", "aou", "ago"),
    ("sep", "set"),
    ("oct", "okt", "ott"),
    ("nov",),
    ("dec", "déc", "dez", "dic"),
]


def draft_language(country: str | None) -> str:
    """'fr' for francophone venues, 'en' otherwise."""
    if country and country.strip().lower() in FRENCH_COUNTRIES:
        return "fr"
    return "en"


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


def default_presentations(band_name: str | None) -> dict[str, str]:
    if is_gipsy_tonic(band_name):
        return dict(_GIPSY_TONIC_PRESENTATIONS)
    name = (band_name or "").strip()
    french = f"Nous sommes {name}. [CHAMP À COMPLÉTER : présentation du groupe]"
    english = f"We are {name}. [TO COMPLETE: who the band is]"
    return {
        "modern_fr": french,
        "manouche_fr": french,
        "modern_en": english,
        "manouche_en": english,
    }


def presentation(profile: BandProfile, modern: bool, language: str) -> str:
    """The band's own introduction, or the default one."""
    key = f"{'modern' if modern else 'manouche'}_{language}"
    own = (profile.presentations or {}).get(key)
    return own or default_presentations(profile.band_name)[key]


def _festival_month(venue: Venue, brief: dict) -> int | None:
    """When the festival starts: from the card first, else from the research."""
    for word in re.findall(r"[^\W\d_]{3,}", (venue.event_dates or "").lower()):
        for number, stems in enumerate(_MONTH_STEMS, start=1):
            if word.startswith(stems):
                return number
    return brief.get("event_month")


def edition_year(month: int, today: date) -> int:
    """The first edition we can still ask for, leaving programmers time."""
    year = max(today.year, TARGET_SEASON_YEAR)
    while (year - today.year) * 12 + month - today.month <= FESTIVAL_NOTICE_MONTHS:
        year += 1
    return year


def _offer(venue: Venue, profile: BandProfile, brief: dict, today: date) -> Offer:
    """What we propose here: the venue's own terms, else the band's, moved to
    a period when this venue has concerts."""
    offer = Offer.model_validate(venue.offer or profile.offer or {})
    season = brief.get("season_months")
    return realistic_period(offer, today, tuple(season) if season else None)


def _question(
    venue: Venue, brief: dict, offer: Offer, language: str, today: date
) -> str:
    french = language == "fr"
    if venue.type == VenueType.festival:
        month = _festival_month(venue, brief)
        if month is not None:
            year = str(edition_year(month, today))
        elif french:
            year = "[CHAMP À COMPLÉTER : année]"
        else:
            year = "[TO COMPLETE: year]"
        if french:
            return f"Auriez-vous une place pour nous dans votre édition {year} ?"
        return f"Would you have a slot for us in your {year} edition?"
    names = _WORDS[language]["days"].split(",")
    days = [names[_DAY_KEYS.index(day)] for day in brief.get("concert_days") or []]
    when = period_text(offer, language)
    if 1 <= len(days) <= 3:
        listed = _WORDS[language]["or"].join(
            [", ".join(days[:-1]), days[-1]] if len(days) > 1 else days
        )
        when += f", {listed}" if french else f", on {listed}"
    if french:
        return f"Auriez-vous une date pour nous {when} ?"
    return f"Would you have a date for us {when}?"


def studio_videos(profile: BandProfile) -> dict[str, str | None]:
    """The videos that are not live, as they appear in an email."""
    return {
        "studio": clean_url(profile.video1_url or "") or None,
        "teaser": clean_url(profile.video2_url or "") or None,
    }


def _videos(profile: BandProfile, language: str) -> str:
    """The live video if there is one, else the studio one; then the teaser."""
    words = _WORDS[language]
    title_gap = "titre de la vidéo" if language == "fr" else "video title"
    missing = f"[{words['gap']}{title_gap}]"
    teaser = words["teaser"]
    if is_gipsy_tonic(profile.band_name):
        teaser = (
            f"{teaser} Mixology" if language == "fr" else "Mixology album teaser"
        )
    first = (profile.video1_url, profile.video1_title, words["studio"])
    if (profile.live_video_url or "").strip():
        first = (profile.live_video_url, profile.live_video_title, "")
    second = (profile.video2_url, profile.video2_title or teaser, "")
    lines = [
        f"- {(title or '').strip() or missing}{mention}"
        f"{words['colon']}{clean_url(url)}"
        for url, title, mention in (first, second)
        if url and url.strip()
    ]
    if not lines:
        return f"[{words['gap']}{'vidéo' if language == 'fr' else 'video'}]"
    return "\n".join([words["videos" if len(lines) == 2 else "video"], *lines])


def _subject(venue: Venue, band_name: str, modern: bool, language: str) -> str:
    title = band_name
    if is_gipsy_tonic(band_name):
        first, second = ("Coltrane", "Django") if modern else ("Django", "Coltrane")
        if language == "fr":
            title += f", de {first} à {second}"
        else:
            title += f", from {first} to {second}"
    return f"{venue.name}{_WORDS[language]['colon']}{title}"[:300]


def assemble(
    venue: Venue, profile: BandProfile, brief: dict, today: date | None = None
) -> tuple[str, str]:
    """Return (subject, body)."""
    today = today or date.today()
    language = draft_language(venue.country)
    words = _WORDS[language]
    band_name = (profile.band_name or "").strip()
    modern = brief["style"] != "manouche_swing"
    offer = _offer(venue, profile, brief, today)

    contact = _first_name(venue.booking_contact) or _first_name(brief["contact_name"])
    who_we_are = presentation(profile, modern, language)
    if brief["visual_arts"] and is_gipsy_tonic(band_name):
        who_we_are += f" {_PAINTINGS[language]}"

    fee = None
    if venue.type != VenueType.festival:
        fee = fee_text(offer, language)
    missing = [r["item"] for r in brief["requested"] if not r["in_email"]]
    epk = (profile.epk_url or "").strip()
    epk_gap = "lien du dossier de presse" if language == "fr" else "press kit link"
    parts = [
        f"{words['hello']} {contact}," if contact else f"{words['hello']},",
        brief["hook"],
        who_we_are,
        _videos(profile, language),
        words["epk"] + (epk or f"[{words['gap']}{epk_gap}]"),
        "\n".join(f"[{words['gap']}{item}]" for item in missing),
        f"{words['fee']}{fee}." if fee else None,
        _question(venue, brief, offer, language, today),
        words["bye"],
        "\n".join(
            line.strip()
            for line in (
                profile.signature_name,
                band_name,
                profile.phone,
                profile.email,
            )
            if line and line.strip()
        ),
    ]
    body = "\n\n".join(part for part in parts if part)
    return _subject(venue, band_name, modern, language), body
