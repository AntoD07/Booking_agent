"""How the band presents itself to Claude: who we are, and how we write.

Every prompt opens with the band's "about" text, and everything Claude writes
as prose (the opening line of a pitch, research notes) follows its "tone"
text, shown in the app as the master prompt. Both are edited in the Band profile panel; the defaults here apply until
a band changes them. The mechanical part of each prompt (what to search, the
JSON reply format) stays in code, so no edit here can break parsing.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Band, BandProfile

# Written from the band's interview with JAZZTIME.
_GIPSY_TONIC_ABOUT = """\
We are Gipsy Tonic, a jazz quartet from Lausanne, Switzerland, playing together for ten years: Cristobal Salvador (clarinet), Antony Doukhan (lead guitar), Sacha Toufani (rhythm guitar) and Bastien Montal (electric bass).

What brought us together is Django Reinhardt and jazz manouche. We are not a cover band: we play his pieces our own way, with respect for the tradition, and look for our own sound. Sacha says Django's music is "like a universe in which we are constantly discovering new facets".

The other half of our sound is 1960s hard bop: John Coltrane, Lee Morgan, Joe Henderson, McCoy Tyner. For us the two belong together. Django was an incredible improviser who brought bebop into his own compositions, and we love the harmonies and colours of hard bop, which come from the blues.

We have played the Django Reinhardt Festival, the Ravensburg Gypsy Jazz Festival and the 2019 Fête des Vignerons in Vevey, along with many local venues and a lot of street concerts.

Our first album, Mixology (eight tracks), came out in September 2026. We plan to record a new one in 2027 and play it at festivals in Switzerland, France, Germany and beyond."""

# The master prompt for pitches, edited by the band. What the reply must look
# like, and the ban on invented facts, are added in app.brief and not editable.
DEFAULT_TONE = """\
AVANT DE RÉDIGER
Cherche d'abord la page booking ou programmation du lieu. Relève le contact, les styles acceptés, la période de la saison, les jours de concert et les informations demandées aux groupes.
Regarde ensuite leur programmation récente. Ne t'arrête pas au premier résultat : compare plusieurs concerts avant de choisir.

L'ACCROCHE
Deux phrases maximum.
1. Un fait précis et vérifié sur leur programmation : un artiste, un projet, une date.
2. Le point commun concret avec notre musique : le répertoire, l'instrumentation ou la démarche.

Par ordre de préférence, choisis :
- un projet qui reprend ou réarrange le hard bop (Miles Davis, John Coltrane, Lee Morgan, Wayne Shorter, Joe Henderson) ou qui joue Django de façon moderne
- un groupe de jazz manouche à leur programme
- un jeune groupe à l'instrumentation originale, qui mêle acoustique et électrique

Pas de compliment, pas de réaction vague comme « ça nous a rendus curieux ».
Sans lien sincère et vérifié, ne propose pas d'accroche. Le mail commencera par notre présentation.

LE STYLE
- Phrases courtes et directes, comme un musicien qui écrit à un programmateur.
- « Nous », jamais « on ». Vouvoiement.
- Pas de tiret comme ponctuation, pas d'énumération par trois, pas de « non seulement… mais aussi ».
- Évite : résonner, faire écho, s'inscrire dans, au croisement de, véritable, vibrant, séduits. En anglais : resonate, vibrant, blend, journey, showcase, perfect fit, thrilled.
- Ne nous décris jamais comme un groupe acoustique : il y a une basse électrique."""


@dataclass(frozen=True)
class Voice:
    about: str
    tone: str


def is_gipsy_tonic(band_name: str | None) -> bool:
    return (band_name or "").strip().casefold() == "gipsy tonic"


def default_about(band_name: str | None) -> str:
    """The starting "about" text. Only our own band gets our own story."""
    name = (band_name or "").strip()
    if is_gipsy_tonic(name):
        return _GIPSY_TONIC_ABOUT
    if name:
        return f"We are {name}, a gypsy jazz (jazz manouche) band."
    return "We are a gypsy jazz (jazz manouche) band."


DEFAULT_VOICE = Voice(about=default_about(None), tone=DEFAULT_TONE)


def voice_of(profile: BandProfile) -> Voice:
    return Voice(
        about=profile.about or default_about(profile.band_name),
        tone=profile.tone or DEFAULT_TONE,
    )


def load_voice(db: Session, band_id: int) -> Voice:
    """The band's voice, for callers that don't already hold its profile."""
    profile = db.scalar(select(BandProfile).where(BandProfile.band_id == band_id))
    if profile is not None:
        return voice_of(profile)
    band = db.get(Band, band_id)
    return Voice(about=default_about(band.name if band else None), tone=DEFAULT_TONE)
