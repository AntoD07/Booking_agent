"""The band's "about" and "tone" texts: editing them, and reaching Claude."""

from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app import discovery, drafting, enrichment
from app.db import SessionLocal
from app.models import Band, Venue, VenueType
from app.voice import DEFAULT_TONE, Voice, default_about, load_voice

# Braces included on purpose: free text must never upset prompt formatting.
VOICE = Voice(about="We are {the} Testers.", tone="Write like {this}.")


@pytest.fixture()
def sent_prompts(monkeypatch):
    """Capture every prompt instead of calling Claude."""
    prompts: list[str] = []

    def fake(client, messages, note=None, deadline=None, **kwargs):
        prompts.append(messages[0]["content"])
        reply = '```json\n{"personalisation": "Une phrase.", "source": null}\n```'
        if "JSON array" in prompts[-1]:
            reply = "```json\n[]\n```"
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=reply)]
        )

    for module in (discovery, drafting, enrichment):
        monkeypatch.setattr(module, "_create_message", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    return prompts


def test_profile_offers_defaults_and_saves_edits(auth_client):
    body = auth_client.get("/api/band-profile").json()
    assert body["about"] is None and body["tone"] is None
    assert "Cristobal Salvador" in body["default_about"]
    assert body["default_tone"] == DEFAULT_TONE

    saved = auth_client.put(
        "/api/band-profile", json={"about": "New story", "tone": "Drily."}
    ).json()
    assert (saved["about"], saved["tone"]) == ("New story", "Drily.")
    # Blank means back to the default.
    reset = auth_client.put("/api/band-profile", json={"tone": "  "}).json()
    assert reset["tone"] is None and reset["about"] == "New story"


def test_another_band_never_inherits_our_story(client):
    assert "Lausanne" in default_about("gipsy tonic ")
    with SessionLocal() as db:
        other = Band(name="Les Autres", password_hash="x")
        db.add(other)
        db.commit()
        voice = load_voice(db, other.id)
    assert "Les Autres" in voice.about
    assert "Tonic" not in voice.about and "Tonic" not in voice.tone


def test_draft_uses_the_edited_voice(auth_client, band, sent_prompts):
    auth_client.put("/api/band-profile", json={"about": VOICE.about, "tone": VOICE.tone})
    with SessionLocal() as db:
        venue = Venue(
            name="Jazz au Lac", type=VenueType.festival, country="France", band_id=band.id
        )
        db.add(venue)
        db.commit()
        venue_id = venue.id
    draft = auth_client.post(f"/api/venues/{venue_id}/drafts").json()
    assert "Une phrase." in draft["body"]
    (prompt,) = sent_prompts
    assert VOICE.about in prompt and VOICE.tone in prompt
    assert DEFAULT_TONE not in prompt
    # The reply format is ours, whatever the band writes.
    assert '"program_links"' in prompt


def test_search_and_fill_uses_the_edited_voice(auth_client, band, sent_prompts):
    auth_client.put("/api/band-profile", json={"about": VOICE.about, "tone": VOICE.tone})
    with SessionLocal() as db:
        venue = Venue(name="Jazz au Lac", type=VenueType.festival, band_id=band.id)
        db.add(venue)
        db.commit()
        venue_id = venue.id
    auth_client.post("/api/research/runs", json={"venue_id": venue_id})
    (prompt,) = sent_prompts
    assert VOICE.about in prompt and VOICE.tone in prompt


def test_scans_and_accept_use_the_edited_voice(auth_client, sent_prompts):
    auth_client.put("/api/band-profile", json={"about": VOICE.about, "tone": VOICE.tone})
    auth_client.post("/api/discovery", json={"artists": ["Rosenberg Trio"]})
    auth_client.post("/api/discovery/general", json={"region": "Bavaria"})
    auth_client.post("/api/discovery/accept", json={"name": "Le Petit Duc"})
    assert len(sent_prompts) == 3
    assert all(VOICE.about in prompt for prompt in sent_prompts)
    assert VOICE.tone in sent_prompts[2]  # the one that writes research notes


def test_opening_line_falls_back_when_its_model_is_refused(client, band, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    asked: list[str] = []

    def fake(client, messages, note=None, deadline=None, model=None):
        asked.append(model)
        if model == drafting.HOOK_MODEL:
            request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.BadRequestError(
                "retention", response=httpx2.Response(400, request=request), body=None
            )
        text = '```json\n{"personalisation": "Une phrase.", "source": null}\n```'
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)]
        )

    monkeypatch.setattr(drafting, "_create_message", fake)
    venue = Venue(name="Jazz au Lac", type=VenueType.festival, band_id=band.id)
    line, _, _ = drafting._research_personalisation(venue, "fr")
    assert line == "Une phrase."
    assert asked == [drafting.HOOK_MODEL, discovery.DISCOVERY_MODEL]
