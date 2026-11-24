"""
Canonical club-name resolution and fixture-level provisional status.

The bug these guard against: football-data.org spells some clubs differently
from the ratings file. A lookup on the raw upstream name misses, silently
falls back to the 1500 default, and a well-supported rating disappears.
"""

import pytest

import serve
from team_names import ALIASES, aliases_for, canonical

ESTABLISHED = "FC Bayern München"
ESTABLISHED_2 = "Arsenal FC"


def _match(home: str, away: str, finished: bool = False) -> dict:
    return {
        "utcDate": "2026-11-20T15:30:00Z",
        "status": "FINISHED" if finished else "SCHEDULED",
        "homeTeam": {"name": home},
        "awayTeam": {"name": away},
        "score": {"fullTime": {"home": 2 if finished else None, "away": 1 if finished else None}},
        "stage": "REGULAR_SEASON",
    }


@pytest.fixture
def fake_upstream(monkeypatch):
    """Serve /api/matches from a controlled fixture list, no network."""
    def install(matches):
        monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
        monkeypatch.setattr(serve, "fetch_matches", lambda *a, **k: matches)
    return install


# --- the mapping itself -------------------------------------------------

def test_alias_map_is_applied():
    assert canonical("TSG 1899 Hoffenheim") == "TSG Hoffenheim"
    assert canonical("FC St. Pauli 1910") == "FC St. Pauli"


def test_unknown_names_pass_through():
    assert canonical("Arsenal FC") == "Arsenal FC"
    assert canonical("Nowhere United") == "Nowhere United"


def test_aliases_for_lists_every_spelling():
    assert set(aliases_for("TSG Hoffenheim")) == {"TSG Hoffenheim", "TSG 1899 Hoffenheim"}


# --- /api/predict -------------------------------------------------------

@pytest.mark.parametrize("upstream,canonical_name", list(ALIASES.items()))
def test_predict_resolves_both_spellings_to_the_same_rating(client, upstream, canonical_name):
    a = client.get("/api/predict", params={"home": upstream, "away": ESTABLISHED_2}).json()
    b = client.get("/api/predict", params={"home": canonical_name, "away": ESTABLISHED_2}).json()
    assert a["home_rating"] == b["home_rating"], "the two spellings disagree"
    assert a["home_rating"] != 1500, f"{upstream} silently fell back to the default"
    assert a["home_is_unrated"] is False
    assert a["home_provisional"] is False


def test_predict_keeps_the_callers_spelling_for_display(client):
    body = client.get("/api/predict", params={"home": "TSG 1899 Hoffenheim", "away": ESTABLISHED_2}).json()
    assert body["home_team"] == "TSG 1899 Hoffenheim"


# --- /api/matches -------------------------------------------------------

@pytest.mark.parametrize("upstream,canonical_name", list(ALIASES.items()))
def test_matches_resolve_alias_ratings(client, fake_upstream, upstream, canonical_name):
    fake_upstream([_match(upstream, ESTABLISHED_2)])
    m = client.get("/api/matches", params={"competition": "BL1"}).json()["matches"][0]
    assert m["home_team"] == upstream, "display name must stay as the provider sent it"
    assert m["home_rating"] != 1500, "rating was not resolved through the alias"
    assert m["home_provisional"] is False
    assert m["home_matches_played"] and m["home_matches_played"] >= 10


def test_matches_report_provisional_for_thin_data(client, fake_upstream):
    fake_upstream([_match(ESTABLISHED, "Sabah FK")])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["away_provisional"] is True
    assert m["away_matches_played"] < 10
    assert m["home_provisional"] is False


def test_matches_report_two_established_clubs_as_solid(client, fake_upstream):
    fake_upstream([_match(ESTABLISHED, ESTABLISHED_2)])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["home_provisional"] is False
    assert m["away_provisional"] is False
    assert m["home_rating"] != 1500 and m["away_rating"] != 1500
