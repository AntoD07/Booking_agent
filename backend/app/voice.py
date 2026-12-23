"""How the band presents itself to Claude: who we are, and how we write.

Every prompt opens with the band's "about" text, and everything Claude writes
as prose (the opening line of a pitch, research notes) follows its "tone"
text. Both are edited in the Band profile panel; the defaults here apply until
a band changes them. The mechanical part of each prompt (what to search, the
JSON reply format) stays in code, so no edit here can break parsing.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Band, BandProfile

# Written from the band's interview with JAZZTIME.
_GIPSY_TONIC_ABOUT = """\
We are Gipsy Tonic, an acoustic jazz quartet from Lausanne, Switzerland, playing together for ten years: Cristobal Salvador (clarinet), Antony Doukhan (lead guitar), Sacha Toufani (rhythm guitar) and Bastien Montal (electric bass).

What brought us together is Django Reinhardt and jazz manouche. We are not a cover band: we play his pieces our own way, with respect for the tradition, and look for our own sound. Sacha says Django's music is "like a universe in which we are constantly discovering new facets".

The other half of our sound is 1960s hard bop: John Coltrane, Lee Morgan, Joe Henderson, McCoy Tyner. For us the two belong together. Django was an incredible improviser who brought bebop into his own compositions, and we love the harmonies and colours of hard bop, which come from the blues.

We have played the Django Reinhardt Festival, Cully Jazz Festival, the Ravensburg Gypsy Jazz Festival and the 2019 Fête des Vignerons in Vevey, along with many local venues and a lot of street concerts.

Our first album, Mixology, came out in September 2026. We plan to record a new one in 2027 and play it at festivals in Switzerland, France, Germany and beyond."""

DEFAULT_TONE = """\
What to mention, in order of preference:
1. an act that reworks or pays tribute to hard bop musicians (Miles Davis, John Coltrane, Lee Morgan, Wayne Shorter, Joe Henderson) or plays Django in a modern way
2. a gypsy jazz act on their bill
3. a young band with an original line-up mixing acoustic and electric sound

How to write:
- Like a musician writing to another music lover. Short, plain sentences, the way we would say it out loud.
- One concrete fact is enough: a name, a concert, a year. Then stop, or say in a few simple words why it caught our eye.
- No compliments on the programme and no grand statement about what we share.
- No dashes as punctuation, no lists of three, no "not only X but also Y".
- Avoid words like: resonate, testament, vibrant, showcase, blend, journey, perfect fit, thrilled, "speaks to us", "at the crossroads of". In French: résonner, faire écho, s'inscrire dans, au croisement de, véritable, vibrant, "nous avons été séduits".
- In French, say "on" for us and "vous" for them."""


@dataclass(frozen=True)
class Voice:
    about: str
    tone: str


def default_about(band_name: str | None) -> str:
    """The starting "about" text. Only our own band gets our own story."""
    name = (band_name or "").strip()
    if name.casefold() == "gipsy tonic":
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
