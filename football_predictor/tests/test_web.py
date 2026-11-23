"""
API contract tests for the web adapter.

These cover the layer the frontend actually depends on: the shape of every
JSON response. If a field the UI reads ever changes, these fail before the
browser does.

Run:
    pytest -q
"""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


@pytest.fixture(scope="module")
def client():
    # import after sys.path is set so `serve` can import the engine modules
    import serve

    return TestClient(serve.app)


def test_health_shape(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert isinstance(body["ratings_count"], int)
    assert isinstance(body["api_key_configured"], bool)
    for key in ("home_advantage", "k_factor", "default_rating"):
        assert key in body["engine"]


def test_ratings_shape(client):
    r = client.get("/api/ratings")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == len(body["teams"])
    for team in body["teams"]:
        assert set(team) == {"team", "rating"}
        assert isinstance(team["rating"], (int, float))
    # sorted highest first
    values = [t["rating"] for t in body["teams"]]
    assert values == sorted(values, reverse=True)


def test_predict_returns_probabilities_that_sum_to_one(client):
    r = client.get("/api/predict", params={"home": "Arsenal", "away": "Chelsea"})
    assert r.status_code == 200
    body = r.json()

    probs = body["probabilities"]
    assert set(probs) == {"home_win", "draw", "away_win"}
    assert abs(sum(probs.values()) - 1.0) < 1e-6
    assert all(0.0 <= v <= 1.0 for v in probs.values())

    # lean must point at whichever outcome is actually highest
    best = max(probs, key=probs.get)
    assert body["lean"]["outcome"] == best
    assert body["lean"]["probability"] == probs[best]


def test_predict_marks_unrated_teams(client):
    body = client.get(
        "/api/predict", params={"home": "Nowhere United", "away": "Nobody FC"}
    ).json()
    assert body["home_is_unrated"] is True
    assert body["away_is_unrated"] is True
    # unrated teams are scored at the engine's default, not invented values
    assert body["home_rating"] == body["away_rating"]


def test_predict_rejects_same_team(client):
    r = client.get("/api/predict", params={"home": "Arsenal", "away": "arsenal"})
    assert r.status_code == 400


def test_predict_requires_both_teams(client):
    assert client.get("/api/predict", params={"home": "Arsenal"}).status_code == 422


def test_matches_without_key_reports_configuration_state(client, monkeypatch):
    monkeypatch.delenv("FOOTBALL_DATA_API_KEY", raising=False)
    r = client.get("/api/matches", params={"competition": "PL"})
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert detail["code"] == "api_key_missing"
    assert "FOOTBALL_DATA_API_KEY" in detail["how"]


def test_index_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "MatchLab" in r.text


def test_static_assets_are_served(client):
    for path in ("/styles.css", "/app.js"):
        assert client.get(path).status_code == 200
