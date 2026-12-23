"""Controls run on a draft before anyone may send it."""

import re

from app.schemas import DraftCheck

MAX_WORDS = 200
MAX_LINKS = 3  # two videos and the press kit

# Said next to every video that is not a live recording.
STUDIO_MENTIONS = {"fr": "filmé dans notre studio", "en": "filmed in our studio"}

_URL = re.compile(r"https?://\S+")
# "[CHAMP À COMPLÉTER : …]" and any other bracketed gap.
_GAP = re.compile(r"\[[^\[\]\n]{2,}\]")
_SIGN_OFFS = ("bien cordialement", "kind regards")


def _message_part(body: str) -> str:
    """The email without its signature."""
    lines = body.split("\n")
    for index, line in enumerate(lines):
        if line.strip().rstrip(",").casefold() in _SIGN_OFFS:
            return "\n".join(lines[:index])
    return body


def count_words(body: str) -> int:
    """Words in the message, leaving out links and the signature."""
    text = _URL.sub(" ", _message_part(body))
    return sum(1 for word in text.split() if any(c.isalnum() for c in word))


def _studio_videos_are_labelled(body: str, urls: list[str]) -> bool:
    """Each studio video says so on its line, and none is called live."""
    for line in body.split("\n"):
        if not any(url in line for url in urls):
            continue
        text = _URL.sub(" ", line).casefold()
        if not any(mention in text for mention in STUDIO_MENTIONS.values()):
            return False
        if re.search(r"\blive\b", text):
            return False
    return True


def check_draft(
    subject: str, body: str, source: str | None, brief: dict | None
) -> list[DraftCheck]:
    words = count_words(body)
    links = len(_URL.findall(body))
    gaps = _GAP.findall(f"{subject}\n{body}")
    questions = _URL.sub(" ", _message_part(body)).count("?")
    hook = (brief or {}).get("hook")
    checks = [
        # Drafts from before these rules can still be recorded as sent.
        DraftCheck(
            code="words",
            ok=words <= MAX_WORDS,
            blocking=brief is not None,
            detail=f"{words}/{MAX_WORDS}",
        ),
        DraftCheck(
            code="links",
            ok=links <= MAX_LINKS,
            blocking=brief is not None,
            detail=f"{links}/{MAX_LINKS}",
        ),
        DraftCheck(
            code="gaps", ok=not gaps, blocking=True, detail=" ".join(gaps) or None
        ),
    ]
    urls = (brief or {}).get("studio_urls")
    if urls:
        labelled = _studio_videos_are_labelled(body, urls)
        checks.append(DraftCheck(code="studio", ok=labelled, blocking=True))
    if hook and hook in body:
        checks.append(
            DraftCheck(code="source", ok=bool(source), blocking=True, detail=source)
        )
    elif brief is not None:
        checks.append(DraftCheck(code="noHook", ok=True, blocking=False))
    if brief is not None:
        checks.append(
            DraftCheck(
                code="question",
                ok=questions == 1,
                blocking=False,
                detail=str(questions),
            )
        )
        checks.append(
            DraftCheck(
                code="guidelines", ok=bool(brief.get("booking_url")), blocking=False
            )
        )
    return checks


def blocking_failures(checks: list[DraftCheck]) -> list[DraftCheck]:
    return [check for check in checks if check.blocking and not check.ok]
