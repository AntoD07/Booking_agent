"""The pitch email: research brief, assembly, and controls before sending."""

import json
from datetime import date
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app import brief as briefs
from app import drafting
from app.draft_checks import MAX_WORDS, check_draft, count_words
from app.links import clean_url
from app.models import BandProfile, Venue, VenueType
from app.offer import fee_text, period_text, realistic_period
from app.schemas import Offer

TODAY = date(2026, 12, 24)
PROGRAMME = "https://club.example/programme"
BOOKING = "https://club.example/booking"
FOUND = {
    "fit": "good",
    "style": "modern_jazz",
    "booking_url": BOOKING,
    "contact_name": "Marie Dupont",
    "contact_email": "booking@club.example",
    "season_months": [9, 5],
    "concert_days": ["sat", "fri"],
    "requested": [
        {"item": "liens audio", "in_email": False},
        {"item": "nom du projet", "in_email": True},
    ],
    "hook": "En mars, vous avez programmé X. Nous jouons aussi Y.",
    "hook_fact": "X, mars 2026",
    "hook_source": PROGRAMME,
}
PROFILE = {
    "signature_name": "Antony Doukhan",
    "phone": "+41 78 679 42 35",
    "email": "booking@gipsytonic.com",
    "epk_url": "https://www.gipsytonic.com/epk",
    "video1_url": "https://www.youtube.com/watch?v=0Fq7dg52E0w&list=RD0&start_radio=1",
    "video1_title": "Un",
    "video2_url": "https://www.youtube.com/watch?v=tdThXfaYVe8&si=FLo4X",
}


def _brief(**changes) -> dict:
    return briefs.clean_brief({**FOUND, **changes}, {PROGRAMME, BOOKING})


def _pitch(found=None, profile=None, **venue):
    fields = {"name": "Le Club", "type": VenueType.jazz_club, "country": "France"}
    return drafting.assemble(
        Venue(**{**fields, **venue}),
        BandProfile(band_name="Gipsy Tonic", **{**PROFILE, **(profile or {})}),
        _brief() if found is None else found,
        TODAY,
    )


@pytest.fixture()
def claude(monkeypatch):
    """Play Claude: returns the given reply, having really seen two pages."""
    state = {"reply": dict(FOUND), "models": [], "refuse": set(), "raw": None}

    def fake(client, messages, note=None, deadline=None, model=None, read_pages=False):
        state["models"].append(model)
        if model in state["refuse"]:
            request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.BadRequestError(
                "retention", response=httpx2.Response(400, request=request), body=None
            )
        text = state["raw"] or f"```json\n{json.dumps(state['reply'])}\n```"
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[
                SimpleNamespace(
                    type="web_search_tool_result",
                    content=[SimpleNamespace(url=PROGRAMME + "/")],
                ),
                SimpleNamespace(
                    type="web_fetch_tool_result", content=SimpleNamespace(url=BOOKING)
                ),
                SimpleNamespace(
                    type="web_search_tool_result",
                    content=SimpleNamespace(error_code="max_uses_exceeded"),
                ),
                SimpleNamespace(type="text", text=text),
            ],
        )

    monkeypatch.setattr(briefs, "_create_message", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    return state


@pytest.fixture()
def venue_id(auth_client):
    auth_client.put("/api/band-profile", json=PROFILE)
    data = {"name": "Le Club", "type": "jazz_club", "country": "France"}
    return auth_client.post("/api/venues", json=data).json()["id"]


# --- The brief ------------------------------------------------------------


def test_a_hook_without_a_page_claude_really_saw_is_dropped():
    for source in (None, "https://made-up.example", 12):
        found = _brief(hook_source=source)
        assert found["hook"] is None and found["hook_source"] is None
    assert _brief(booking_url="https://made-up.example")["requested"] == []


@pytest.mark.parametrize(
    "junk", [{k: v for k in FOUND} for v in (None, 3, "x", [], {}, [None], [{}], True)]
)
def test_any_reply_still_makes_an_email(junk):
    subject, body = _pitch(briefs.clean_brief(junk, {PROGRAMME, BOOKING}))
    assert subject and "Gipsy Tonic" in body


# --- The email ------------------------------------------------------------


def test_email_order_length_links_and_signature():
    subject, body = _pitch(_brief(requested=[]))
    marks = [
        "Bonjour Marie,",
        FOUND["hook"],
        "Nous sommes Gipsy Tonic",
        "- Un (filmé dans notre studio) : https://www.youtube.com/watch?v=0Fq7dg52E0w\n",
        "- Teaser de l'album Mixology : "
        "https://www.youtube.com/watch?v=tdThXfaYVe8\n",
        "https://www.gipsytonic.com/epk",
        "Auriez-vous une date pour nous entre mars et mai 2027, "
        "un vendredi ou un samedi ?",
        "Bien cordialement,",
        "Antony Doukhan\nGipsy Tonic\n+41 78 679 42 35\nbooking@gipsytonic.com",
    ]
    positions = [body.index(mark) for mark in marks]
    assert positions == sorted(positions)
    assert count_words(body) <= MAX_WORDS
    assert subject == "Le Club : Gipsy Tonic, de Coltrane à Django"
    assert PROGRAMME not in body  # the source is for the reviewer only


@pytest.mark.parametrize("language", ["France", "Italy"])
@pytest.mark.parametrize("style", ["modern_jazz", "manouche_swing"])
def test_default_texts_follow_the_rules(language, style):
    subject, body = _pitch(_brief(style=style, requested=[]), country=language)
    low = body.lower()
    for word in ("acousti", "toile", "canvas", "liner", "cully", "rider", "fiche"):
        assert word not in low
    assert " on " not in low.replace("on a friday", "")
    assert (low.index("django") < low.index("coltrane")) == (style != "modern_jazz")
    assert all(c.ok for c in check_draft(subject, body, PROGRAMME, _brief()))


def test_live_video_takes_the_studio_ones_place():
    live = {
        "live_video_url": "https://youtu.be/live?si=x",
        "live_video_title": "Au club",
    }
    body = _pitch(profile=live)[1]
    assert "Deux vidéos :\n- Au club : https://youtu.be/live\n- Teaser" in body
    assert "0Fq7dg52E0w" not in body
    english = _pitch(country="Italy")[1]
    assert "(filmed in our studio): https" in english
    assert "Mixology album teaser: https" in english


def test_studio_video_can_never_pass_for_live():
    found = {**_brief(), "videos": {"studio": "https://youtu.be/a", "teaser": "https://youtu.be/t"}}

    def ok(line):
        checks = {c.code: c for c in check_draft("s", line, None, found)}
        assert checks["studio"].blocking
        return checks["studio"].ok

    assert ok("- Un (filmé dans notre studio) : https://youtu.be/a")
    assert not ok("- Un : https://youtu.be/a")
    assert not ok("- Live (filmé dans notre studio) : https://youtu.be/a")
    assert ok("- Teaser : https://youtu.be/t")
    assert not ok("- Teaser live : https://youtu.be/t")
    assert ok("- Un live : https://youtu.be/b")


def test_studio_mention_may_wrap_or_sit_above_the_link():
    studio = "https://www.youtube.com/watch?v=0Fq7dg52E0w"
    teaser = "https://www.youtube.com/watch?v=tdThXfaYVe8"
    found = {**_brief(hook=None), "videos": {"studio": studio, "teaser": teaser}}

    def failed(body):
        return [c.code for c in check_draft("s", body, None, found) if not c.ok]

    body = f"""Bonjour,

Deux vidéos :
- The Gigolo (Lee Morgan), notre arrangement, filmé dans notre studio :
{studio}
- Mixology, le teaser de l'album :
  {teaser}

Notre dossier de presse : https://www.gipsytonic.com/epk

Auriez-vous une place pour nous dans votre édition 2028 ?

Bien cordialement,
"""
    assert failed(body) == []
    assert failed(body.replace("filmé dans notre", "filmé dans\nnotre")) == []
    assert failed(body.replace(", filmé dans notre studio", "")) == ["studio"]
    # The mention on the teaser does not cover the studio video.
    moved = body.replace(", filmé dans notre studio", "").replace(
        "l'album :", "l'album, filmé dans notre studio :"
    )
    assert failed(moved) == ["studio"]
    assert failed(body.replace("le teaser", "le live")) == ["studio"]


def test_paintings_only_for_a_visual_arts_venue():
    assert "Tara Harris" in _pitch(_brief(visual_arts=True))[1]
    assert "Tara Harris" not in _pitch(_brief(visual_arts="maybe"))[1]


def test_without_a_hook_the_email_starts_with_the_band():
    body = _pitch(_brief(hook=None))[1]
    assert body.startswith("Bonjour Marie,\n\nNous sommes Gipsy Tonic")


def test_another_band_never_gets_our_story():
    body = _pitch(profile={"presentations": None}, name="X")[1]
    assert "Mixology" in body
    other = BandProfile(band_name="Les Autres", **PROFILE)
    subject, body = drafting.assemble(
        Venue(name="X", type=VenueType.bar), other, _brief(), TODAY
    )
    assert "Mixology" not in body and "Coltrane" not in subject + body


@pytest.mark.parametrize(
    ("dates", "year"),
    [
        ("12-14 July 2026", 2027),
        ("mars 2027", 2028),
        ("Juni", 2028),
        ("août", 2027),
        ("mardi 6 juillet 2027", 2027),
        ("Marché couvert, 3 au 18 juillet", 2027),
        # Today is 24 December: six months away is 24 June.
        ("23-28 June 2027", 2028),
        ("du 24 au 28 juin 2027", 2027),
        ("June 25 to 28", 2027),
        ("1er juin", 2028),
    ],
)
def test_festival_leaves_six_months_notice(dates, year):
    body = _pitch(type=VenueType.festival, event_dates=dates)[1]
    assert f"votre édition {year} ?" in body
    assert "cachet" not in body


@pytest.mark.parametrize(
    ("dates", "deadline", "year"),
    [
        ("10 juin", date(2027, 1, 1), 2027),  # still open, under six months
        ("10 juin", date(2026, 12, 1), 2027),  # open until the month ends
        ("10 juin", date(2026, 11, 1), 2028),  # closed for 2027
        ("10 juillet", date(2026, 11, 1), 2028),  # closed, though far enough
        ("10 juillet", date(2026, 3, 1), 2027),  # that was for 2026
        ("10 juin", date(2026, 3, 1), 2028),  # same, but 2027 is too close
        ("10 juin", date(2027, 11, 1), 2028),
    ],
)
def test_festival_edition_follows_the_deadline(dates, deadline, year):
    body = _pitch(
        type=VenueType.festival, event_dates=dates, application_deadline=deadline
    )[1]
    assert f"votre édition {year} ?" in body


def test_festival_with_unknown_month_asks_to_complete_the_year():
    body = _pitch(type=VenueType.festival)[1]
    assert "[CHAMP À COMPLÉTER : année]" in body


@pytest.mark.parametrize(
    ("offer", "season", "expected"),
    [
        ({}, None, ("2027-03", "2027-06")),
        ({}, (9, 5), ("2027-03", "2027-05")),
        ({"period_start": "2027-06", "period_end": "2027-10"}, (9, 5), ("2027-09", "2027-10")),
        ({"period_start": "2025-01", "period_end": "2025-03"}, None, ("2027-03", "2027-06")),
        ({"period_start": "2027-07", "period_end": "2027-08"}, (9, 6), ("2027-09", "2027-11")),
        ({"period_start": "2027-10"}, None, ("2027-10", "2028-01")),
        ({}, (6, 8), ("2027-06", "2027-08")),
    ],
)
def test_realistic_period(offer, season, expected):
    result = realistic_period(Offer(**offer), TODAY, season)
    assert (result.period_start, result.period_end) == expected


def test_period_and_fee_read_well_in_both_languages():
    offer = Offer(
        period_start="2027-11", period_end="2028-02", fee_min=1200, fee_max=800
    )
    assert period_text(offer, "fr") == "entre novembre 2027 et février 2028"
    assert period_text(offer, "en") == "between November 2027 and February 2028"
    assert fee_text(offer, "fr").replace("\u00a0", " ") == "800 à 1 200 €"
    assert fee_text(offer, "en") == "€800 to €1,200"
    assert fee_text(Offer(), "fr") is None
    assert period_text(Offer(period_start="2027-04"), "fr") == "à partir d'avril 2027"


def test_youtube_links_are_cleaned_and_others_left_alone():
    assert clean_url("https://youtu.be/a?si=b&t=30") == "https://youtu.be/a?t=30"
    assert clean_url("https://x.example/?list=1") == "https://x.example/?list=1"
    assert clean_url("https://[bad") == "https://[bad"


# --- Drafting and sending -------------------------------------------------


def test_draft_keeps_its_research_and_fills_the_contact(
    auth_client, draft_for, claude, venue_id
):
    offer = {"fee_min": 800, "fee_max": 1200, "currency": "CHF"}
    draft = draft_for(venue_id, offer=offer)["draft"]
    assert draft["source"] == PROGRAMME
    assert draft["brief"]["hook_fact"] == "X, mars 2026"
    assert "800 à 1\u00a0200\u00a0CHF" in draft["body"]
    venue = auth_client.get(f"/api/venues/{venue_id}").json()
    assert venue["contact_email"] == "booking@club.example"
    assert venue["field_sources"]["contact_email"] == BOOKING
    assert venue["offer"]["fee_min"] == 800


def test_incomplete_email_cannot_be_approved_or_sent(
    auth_client, draft_for, claude, venue_id
):
    draft = draft_for(venue_id)["draft"]
    failed = [c["code"] for c in draft["checks"] if c["blocking"] and not c["ok"]]
    assert failed == ["gaps"] and "liens audio" in draft["body"]
    url = f"/api/drafts/{draft['id']}"
    for status in ("approved", "sent"):
        assert auth_client.patch(url, json={"status": status}).status_code == 422
    fixed = draft["body"].replace("[CHAMP À COMPLÉTER : liens audio]\n\n", "")
    ok = auth_client.patch(url, json={"body": fixed, "status": "approved"})
    assert ok.status_code == 200
    # Breaking an approved email takes the approval back.
    broken = auth_client.patch(url, json={"body": fixed + " mot" * 200}).json()
    assert broken["status"] == "approved"  # words after the sign-off don't count
    longer = auth_client.patch(url, json={"body": "mot " * 201 + fixed}).json()
    assert longer["status"] == "draft"


def test_approval_can_override_the_checks(auth_client, draft_for, claude, venue_id):
    draft = draft_for(venue_id)["draft"]
    url = f"/api/drafts/{draft['id']}"
    # Only approving can override, never sending straight away.
    forced = {"status": "sent", "override": True}
    assert auth_client.patch(url, json=forced).status_code == 422
    approved = auth_client.patch(url, json={"status": "approved", "override": True})
    assert approved.json()["status"] == "approved"
    # Still incomplete, and shown as such. A new edit needs a new approval.
    assert any(c["blocking"] and not c["ok"] for c in approved.json()["checks"])
    same = auth_client.patch(url, json={"body": draft["body"]}).json()
    assert same["status"] == "approved"
    edited = auth_client.patch(url, json={"body": draft["body"] + "\nPS"}).json()
    assert edited["status"] == "draft"
    auth_client.patch(url, json={"status": "approved", "override": True})
    assert auth_client.patch(url, json={"status": "sent"}).json()["status"] == "sent"


def test_poor_fit_warns_first_then_drafts_on_request(
    auth_client, draft_for, claude, venue_id
):
    claude["reply"].update(fit="poor", fit_reason="Uniquement du métal.")
    warned = draft_for(venue_id)
    assert (warned["status"], warned["message"]) == ("warned", "Uniquement du métal.")
    assert auth_client.get(f"/api/venues/{venue_id}/drafts").json() == []
    assert draft_for(venue_id, force=True)["status"] == "done"
    assert len(claude["models"]) == 1  # the research was not paid for twice


def test_model_choice_and_fallback(auth_client, draft_for, claude, venue_id):
    bad = auth_client.put("/api/band-profile", json={"pitch_model": "gpt"})
    assert bad.status_code == 422
    auth_client.put("/api/band-profile", json={"pitch_model": "claude-haiku-5-5"})
    draft_for(venue_id)
    claude["refuse"] = {"claude-haiku-5-5"}
    assert draft_for(venue_id)["status"] == "done"
    assert claude["models"] == [
        "claude-haiku-5-5",
        "claude-haiku-5-5",
        "claude-sonnet-5-6",
    ]


@pytest.mark.parametrize("prompt", ["{", "}}{{", "{hook} {0} %s", "Réponds en poème."])
def test_no_master_prompt_can_crash_drafting(
    auth_client, draft_for, claude, venue_id, prompt
):
    saved = auth_client.put("/api/band-profile", json={"tone": prompt, "about": prompt})
    assert saved.status_code == 200
    assert draft_for(venue_id)["status"] == "done"
    # Even if it talks Claude out of the reply format: a clear failure.
    claude["raw"] = "Voici un poème"
    failed = draft_for(venue_id)
    assert failed["status"] == "failed" and failed["message"]


def test_own_presentation_replaces_the_default(
    auth_client, draft_for, claude, venue_id
):
    own = {"modern_fr": "Notre texte {à nous}.", "modern_en": "  "}
    body = auth_client.put("/api/band-profile", json={"presentations": own}).json()
    assert body["presentations"] == {"modern_fr": "Notre texte {à nous}."}
    assert "Notre texte {à nous}." in draft_for(venue_id)["draft"]["body"]


def test_jobs_are_private_to_their_band(auth_client):
    assert auth_client.get("/api/draft-jobs/nope").status_code == 404
