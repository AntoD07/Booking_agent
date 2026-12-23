"""Tidy links before they go into an email."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# YouTube parameters that only track the click or drag a playlist along.
_NOISE = {"list", "start_radio", "si", "index", "pp", "feature", "ab_channel"}


def clean_url(url: str) -> str:
    """Drop tracking parameters from a YouTube link; leave others alone."""
    url = url.strip()
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    except ValueError:
        return url
    if host not in {"youtube.com", "youtu.be", "music.youtube.com"}:
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in _NOISE]
    return urlunsplit(parts._replace(query=urlencode(query)))
