"""
Leakage guards for the public API surface.

These are written against the live routes rather than against a hypothetical
provider adapter, so they keep holding as the Banker code changes. They prove
two things the Phase C2 design depends on:

1. no raw provider odds structure can appear in a public response;
2. no credential can appear in a public response;
3. the provider integration is still disconnected, so a future connection
   cannot arrive unnoticed.

When Phase C2 is authorised these tests must be revisited deliberately, not
deleted quietly.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

#: The complete set of top-level keys /api/banker may return.
BANKER_KEYS = {
    # day and verdict
    "date", "state", "reason", "detail", "today",
    # published record
    "history", "performance", "quarantined_records",
    # evaluation detail
    "legs", "candidates", "evaluated", "eligible", "threshold", "max_legs",
    "combined_odds",
    # how much of the calendar could be read
    "competitions_checked", "competitions_failed",
    # internal, unvalidated, never rendered as a win probability
    "independence_estimate",
}

#: Fields that would indicate a raw provider odds feed rather than a
#: MatchLab-derived publication.
RAW_ODDS_MARKERS = ("bookmakers", "sport_key", "commence_time", "apiKey",
                    "x-requests", "outcomes")


@pytest.fixture(scope="module")
def client():
    import serve
    return TestClient(serve.app)


def _walk_keys(node):
    """Every dict key anywhere in a JSON structure."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_keys(item)


def test_banker_payload_carries_no_raw_odds_feed(client):
    body = client.get("/api/banker").json()
    keys = set(_walk_keys(body))
    leaked = keys & set(RAW_ODDS_MARKERS)
    assert leaked == set(), f"raw provider structure leaked: {sorted(leaked)}"


def test_banker_top_level_keys_are_an_allowlist(client):
    body = client.get("/api/banker").json()
    unexpected = set(body) - BANKER_KEYS
    assert unexpected == set(), f"unexpected public keys: {sorted(unexpected)}"


def test_provider_credential_never_reaches_a_public_response(client, monkeypatch):
    """A credential in the environment must not surface in any response."""
    sentinel = "SENTINEL-ODDS-KEY-do-not-leak-1234567890"
    monkeypatch.setenv("ODDS_API_KEY", sentinel)
    monkeypatch.setenv("THE_ODDS_API_KEY", sentinel)
    for route in ("/api/health", "/api/banker", "/api/ratings"):
        response = client.get(route)
        assert sentinel not in response.text, f"credential leaked at {route}"
        assert sentinel not in json.dumps(dict(response.headers))


def test_banker_never_echoes_a_bookmaker_list(client):
    """One attested price per leg is permitted; a bookmaker list is not."""
    body = client.get("/api/banker").json()
    text = json.dumps(body)
    assert "bookmakers" not in text
    assert "bookmaker_keys" not in text


def test_provider_integration_remains_disconnected():
    """No application module may reference the provider host or its key.

    Phase C1 and C2 preparation are documentation-only. If this test fails,
    something wired the provider up without a reviewable decision.
    """
    offenders = []
    for path in sorted(BASE.glob("*.py")):
        if path.name.startswith("test_"):
            continue
        text = path.read_text()
        for marker in ("the-odds-api.com", "ODDS_API_KEY", "api.the-odds"):
            if marker in text:
                offenders.append(f"{path.name}: {marker}")
    assert offenders == [], f"provider wiring found: {offenders}"
