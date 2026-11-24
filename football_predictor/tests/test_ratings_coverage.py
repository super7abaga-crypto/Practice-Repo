"""
Coverage and provenance tests for the rebuilt ratings snapshot.

These assert the properties the rebuild promises: broad club coverage, a
plausible rating band, traceable provenance for every rating, honest
provisional labelling, and no duplicate clubs hiding behind name variants.
"""

import json
import re
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
SNAPSHOT = BASE / "data" / "ratings_snapshot.json"
PROVENANCE = BASE / "data" / "ratings_provenance.json"
THRESHOLD = 10


def _snapshot() -> dict:
    return json.loads(SNAPSHOT.read_text())


def _provenance() -> dict:
    return json.loads(PROVENANCE.read_text())


def _normalise(name: str) -> str:
    """Crude club-name normaliser used only to spot duplicate entries."""
    n = name.lower()
    n = re.sub(r"\b(fc|cf|ac|afc|sk|fk|sc|sv|vfb|vfl|tsg|as|ss|ssc|us|cd|ud|rc|club|de)\b", " ", n)
    n = re.sub(r"[^a-z ]", "", n)
    return " ".join(sorted(set(n.split())))


def test_snapshot_covers_many_clubs():
    snap = _snapshot()
    assert len(snap) >= 190, f"only {len(snap)} clubs rated"


def test_ratings_are_within_a_plausible_band():
    for team, rating in _snapshot().items():
        assert 1000 <= rating <= 2200, f"{team} has implausible rating {rating}"


def test_every_rated_club_has_provenance():
    snap = _snapshot()
    clubs = _provenance()["clubs"]
    missing = sorted(set(snap) - set(clubs))
    assert not missing, f"clubs with a rating but no provenance: {missing[:5]}"


def test_provenance_rating_matches_snapshot():
    snap = _snapshot()
    for team, entry in _provenance()["clubs"].items():
        assert entry["rating"] == pytest.approx(snap[team], abs=0.05)


def test_every_club_has_at_least_one_match():
    for team, entry in _provenance()["clubs"].items():
        assert entry["matches"] >= 1, f"{team} rated from zero matches"


def test_provisional_flag_follows_the_threshold():
    for team, entry in _provenance()["clubs"].items():
        expected = entry["matches"] < THRESHOLD
        assert entry["provisional"] is expected, f"{team}: {entry['matches']} matches, provisional={entry['provisional']}"


def test_no_duplicate_clubs_behind_name_variants():
    seen = {}
    for team in _snapshot():
        key = _normalise(team)
        assert key not in seen, f"likely duplicate: {team!r} and {seen[key]!r}"
        seen[key] = team


def test_alias_map_collapsed_the_known_duplicates():
    snap = _snapshot()
    assert "TSG Hoffenheim" in snap
    assert "TSG 1899 Hoffenheim" not in snap
    assert "FC St. Pauli" in snap
    assert "FC St. Pauli 1910" not in snap


def test_champions_league_clubs_are_all_rated():
    clubs = _provenance()["clubs"]
    with_cl = [t for t, e in clubs.items() if "CL" in e["competitions"]]
    assert len(with_cl) >= 36, f"only {len(with_cl)} clubs have Champions League history"


def test_provenance_documents_its_sources():
    meta = _provenance()["generated_from"]
    assert meta["source"].startswith("football-data.org")
    assert set(meta["competitions"]) == {"PL", "PD", "BL1", "SA", "FL1", "CL", "DED", "PPL"}
    assert meta["seasons"] == ["2024/25", "2025/26", "2026/27"]
    assert meta["matches_replayed"] > 5000


def test_attribution_is_published(client):
    """football-data.org terms §7.1 requires this exact wording, visibly."""
    html = client.get("/").text
    assert "Football data provided by the" in html
    assert "Football-Data.org" in html


def test_ratings_endpoint_exposes_provenance(client):
    body = client.get("/api/ratings").json()
    assert body["count"] == len(body["teams"])
    assert isinstance(body["provisional_count"], int)
    team = body["teams"][0]
    assert {"matches_played", "provisional", "competitions", "through"} <= set(team)


def test_predict_reports_provisional_status(client):
    body = client.get("/api/predict", params={"home": "FC Bayern München", "away": "Sabah FK"}).json()
    assert body["home_provisional"] is False
    assert body["away_provisional"] is True
    assert body["away_matches_played"] < THRESHOLD
    assert sum(body["probabilities"].values()) == pytest.approx(1.0, abs=1e-6)


def test_unknown_team_is_treated_as_provisional(client):
    body = client.get("/api/predict", params={"home": "Nowhere United", "away": "FC Bayern München"}).json()
    assert body["home_provisional"] is True
    assert body["home_matches_played"] is None
