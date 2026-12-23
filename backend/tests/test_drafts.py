from datetime import date

from app import drafting
from app.db import SessionLocal
from app.models import Venue, VenueStatus, VenueType


def _make_venue(db, band_id, **overrides):
    defaults = {"name": "Jazz au Lac", "type": VenueType.festival, "country": "France"}
    defaults.update(overrides)
    venue = Venue(**defaults, band_id=band_id)
    db.add(venue)
    db.commit()
    db.refresh(venue)
    return venue


def _no_key(monkeypatch):
    """Force the placeholder personalisation path (no Claude call)."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


# --- Band profile ---------------------------------------------------------


def test_profile_created_with_band_defaults(auth_client):
    body = auth_client.get("/api/band-profile").json()
    assert body["band_name"] == "Gipsy Tonic"
    assert body["signature_name"] == "Antony Doukhan"
    assert body["epk_url"] is None


def test_profile_update_persists(auth_client):
    auth_client.get("/api/band-profile")  # create it
    response = auth_client.put(
        "/api/band-profile",
        json={"epk_url": "https://gipsytonic.com/epk", "phone": "+41 78 679 42 35"},
    )
    assert response.status_code == 200
    assert response.json()["epk_url"] == "https://gipsytonic.com/epk"
    # Band name kept its default (partial update).
    assert response.json()["band_name"] == "Gipsy Tonic"


def test_profile_blank_name_rejected(auth_client):
    auth_client.get("/api/band-profile")
    assert auth_client.put("/api/band-profile", json={"band_name": "  "}).status_code == 422


def test_generate_unknown_venue_404(auth_client, monkeypatch):
    _no_key(monkeypatch)
    assert auth_client.post("/api/venues/9999/drafts").status_code == 404


# --- Editing / sending ----------------------------------------------------


def test_patch_body_and_mark_sent_advances_venue(auth_client, band, draft_for, monkeypatch):
    _no_key(monkeypatch)
    with SessionLocal() as db:
        venue = _make_venue(db, band.id, status=VenueStatus.draft_ready)
        vid = venue.id
    draft_id = draft_for(vid)["draft"]["id"]

    edited = auth_client.patch(
        f"/api/drafts/{draft_id}", json={"body": "My own final wording."}
    )
    assert edited.status_code == 200
    assert edited.json()["body"] == "My own final wording."

    sent = auth_client.patch(f"/api/drafts/{draft_id}", json={"status": "sent"})
    assert sent.json()["status"] == "sent"
    with SessionLocal() as db:
        venue = db.get(Venue, vid)
        assert venue.status == VenueStatus.sent
        assert venue.last_contact == date.today()


def test_mark_sent_does_not_drag_back_a_confirmed_venue(
    auth_client, band, draft_for, monkeypatch
):
    _no_key(monkeypatch)
    with SessionLocal() as db:
        venue = _make_venue(db, band.id, status=VenueStatus.confirmed)
        vid = venue.id
    draft_id = draft_for(vid)["draft"]["id"]
    auth_client.patch(f"/api/drafts/{draft_id}", json={"status": "sent"})
    with SessionLocal() as db:
        # Still confirmed — a sent pitch must not reset a further-along card.
        assert db.get(Venue, vid).status == VenueStatus.confirmed


def test_patch_blank_body_rejected(auth_client, band, draft_for, monkeypatch):
    _no_key(monkeypatch)
    with SessionLocal() as db:
        vid = _make_venue(db, band.id).id
    draft_id = draft_for(vid)["draft"]["id"]
    assert auth_client.patch(f"/api/drafts/{draft_id}", json={"body": "  "}).status_code == 422


def test_list_and_delete_drafts(auth_client, band, draft_for, monkeypatch):
    _no_key(monkeypatch)
    with SessionLocal() as db:
        vid = _make_venue(db, band.id).id
    first = draft_for(vid)["draft"]["id"]
    draft_for(vid)
    listed = auth_client.get(f"/api/venues/{vid}/drafts").json()
    assert len(listed) == 2

    assert auth_client.delete(f"/api/drafts/{first}").status_code == 204
    assert len(auth_client.get(f"/api/venues/{vid}/drafts").json()) == 1


# --- Drafting unit logic --------------------------------------------------


def test_first_name_ignores_role_words():
    assert drafting._first_name("Programmation générale") is None
    assert drafting._first_name("Jean-Marc Lefèvre") == "Jean-Marc"
    assert drafting._first_name(None) is None
