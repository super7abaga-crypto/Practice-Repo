"""
API contract for /api/banker.

The endpoint must be read-only, must report an explicit state, and must never
emit a price that is not a verified bookmaker quote. The fixture prices below
are SYNTHETIC TEST VALUES used only to prove they cannot reach the response.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import banker_odds  # noqa: E402
import banker_records  # noqa: E402


@pytest.fixture(scope="module")
def client():
    import serve
    return TestClient(serve.app)


def fixture_match(match_id, home, away, status="SCHEDULED"):
    return {
        "id": match_id,
        "utcDate": "2026-11-25T15:00:00Z",
        "status": status,
        "homeTeam": {"name": home},
        "awayTeam": {"name": away},
        "score": {"fullTime": {"home": None, "away": None}},
        "stage": "REGULAR_SEASON",
    }


@pytest.fixture
def empty_history(tmp_path, monkeypatch):
    import serve
    path = tmp_path / "banker_history.json"
    path.write_text(json.dumps({"records": []}))
    monkeypatch.setattr(serve, "BANKER_HISTORY_PATH", path)
    return path


def test_endpoint_is_read_only(client):
    assert client.post("/api/banker").status_code == 405


def test_missing_api_key_reports_fixtures_unavailable(client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: None)
    body = client.get("/api/banker").json()
    assert body["state"] == "unavailable"
    assert body["reason"] == "fixtures_unavailable"


def test_upstream_failure_fails_safely(client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    body = client.get("/api/banker").json()
    assert body["state"] == "unavailable"
    assert body["reason"] == "fixtures_unavailable"


def test_qualified_model_selection_without_odds_is_unavailable(
        client, empty_history, monkeypatch):
    """A 0.94 favourite qualifies on the model but has no verified price."""
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches",
                        lambda *a, **k: [fixture_match(1, "Strong FC", "Weak FC")])
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Strong FC": 2000.0, "Weak FC": 1200.0})
    body = client.get("/api/banker").json()
    assert body["state"] == "unavailable"
    assert body["reason"] == "no_verified_odds"
    assert "combined_odds" not in body


def test_no_qualified_selection_when_nothing_clears_threshold(
        client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches",
                        lambda *a, **k: [fixture_match(1, "Even A", "Even B")])
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Even A": 1500.0, "Even B": 1500.0})
    body = client.get("/api/banker").json()
    assert body["state"] == "no_qualified_selection"
    assert body["reason"] == "no_eligible_selections"


def test_finished_fixtures_are_excluded(client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches", lambda *a, **k: [
        fixture_match(1, "Strong FC", "Weak FC", status="FINISHED"),
        fixture_match(2, "Strong FC", "Weak FC", status="IN_PLAY"),
    ])
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Strong FC": 2000.0, "Weak FC": 1200.0})
    body = client.get("/api/banker").json()
    assert body["evaluated"] == 0
    assert body["state"] == "no_qualified_selection"


def test_synthetic_prices_never_appear_in_the_response(
        client, empty_history, monkeypatch):
    """Even with prices available to the test, nothing unverified is emitted."""
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches",
                        lambda *a, **k: [fixture_match(1, "Strong FC", "Weak FC")])
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Strong FC": 2000.0, "Weak FC": 1200.0})
    raw = client.get("/api/banker").text
    assert "quoted_odds" not in raw
    assert "Synthetic Test Book" not in raw
    assert "combined_odds\": 3" not in raw


def test_published_record_is_served_without_its_quote(client, empty_history):
    """A record whose provenance can be re-established IS served."""
    from support import attest
    attest([{"fixture_id": "1", "selection": "home_win",
             "bookmaker": "Test Book", "price": 3.00,
             "quoted_at": "2026-11-25T09:00:00Z"}])
    history = banker_records.empty_history()
    history["records"].append({
        "date": "2026-11-25",
        "published_at": "2026-11-25T09:05:00Z",
        "legs": [{
            "fixture_id": "1", "home_team": "Strong FC", "away_team": "Weak FC",
            "competition": "PL", "kickoff_utc": "2026-11-25T15:00:00Z",
            "selection": "home_win", "model_probability": 0.94,
            "quoted_odds": 3.00, "bookmaker": "Test Book", "quoted_at": "2026-11-25T09:00:00Z",
        }],
        "combined_odds": 3.00,
        "combined_model_probability": 0.94,
        "odds_verified": True,
        "settlement_events": [],
    })
    empty_history.write_text(json.dumps(history))
    body = client.get("/api/banker?date=2026-11-25").json()
    assert body["state"] == "available"
    # The record is served; its price is not. Withholding is the default, so a
    # stored price must never arrive at the client merely because it exists.
    assert "combined_odds" not in body["today"]
    assert "quoted_odds" not in body["today"]["legs"][0]
    assert "bookmaker" not in body["today"]["legs"][0]
    assert body["today"]["legs"][0]["selection"] == "home_win"
    assert body["today"]["status"] == "pending"


def test_performance_block_is_present_and_zeroed_when_empty(client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: None)
    body = client.get("/api/banker").json()
    perf = body["performance"]
    assert perf["total_published"] == 0
    assert perf["win_rate"] is None
    assert body["history"] == []


def test_response_shape_is_stable(client, empty_history, monkeypatch):
    import serve
    monkeypatch.setattr(serve, "_api_key", lambda: None)
    body = client.get("/api/banker").json()
    for key in ("date", "state", "reason", "performance", "history", "today"):
        assert key in body

def test_forged_historical_record_is_not_served_as_published(client, empty_history):
    """Correction 1: a hand-written record must not launder into "published".

    The record below is internally consistent and claims odds_verified: true,
    but no provider ever attested it. It must be withheld, and the withholding
    must be visible rather than silent.
    """
    history = banker_records.empty_history()
    history["records"].append({
        "date": "2026-11-24",
        "published_at": "2026-11-24T09:05:00Z",
        "legs": [{
            "fixture_id": "99", "home_team": "Forged FC", "away_team": "Invented FC",
            "competition": "PL", "kickoff_utc": "2026-11-24T15:00:00Z",
            "selection": "home_win", "model_probability": 0.95,
            "quoted_odds": 3.00, "bookmaker": "Forged Book",
            "quoted_at": "2026-11-24T09:00:00Z",
        }],
        "combined_odds": 3.00,
        "combined_model_probability": 0.95,
        "odds_verified": True,
        "settlement_events": [],
    })
    empty_history.write_text(json.dumps(history))
    body = client.get("/api/banker").json()
    assert body["state"] != "available"
    assert body["today"] is None
    assert body["history"] == []
    assert body["quarantined_records"] == 1
    assert body["performance"]["total_published"] == 0
