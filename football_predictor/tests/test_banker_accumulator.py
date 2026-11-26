"""
Accumulator search: the 2.73-5.86 band, subset choice and reason codes.

Prices here are SYNTHETIC TEST VALUES. They carry a fabricated attestation so
the plumbing can be exercised; none is a real quote. The point of these tests
is the selection arithmetic and the honesty of the reported reason, not odds.
"""

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import banker_odds as odds
import banker_service as svc
from banker_selection import Candidate, Leg, select_accumulator


@pytest.fixture(scope="module")
def client():
    """Defined locally so pytest-django's `client` fixture cannot hijack it."""
    import serve
    return TestClient(serve.app)


@pytest.fixture
def empty_history(tmp_path, monkeypatch):
    import serve
    path = tmp_path / "banker_history.json"
    path.write_text(json.dumps({"records": []}))
    monkeypatch.setattr(serve, "BANKER_HISTORY_PATH", path)
    return path

STAMP = "2026-11-26T09:00:00Z"
BOOK = "Synthetic Test Book (not a real bookmaker)"


def cand(fid, p, comp="PL"):
    return Candidate(fid, "Home", "Away", comp, "2026-11-26T15:00:00Z",
                     {"home_win": p, "draw": (1 - p) * 0.4,
                      "away_win": (1 - p) * 0.6})


def verified(price, fid="a", selection="home_win"):
    from support import attest
    quote = odds.parse_quote(price, BOOK, STAMP)
    attest([{"fixture_id": fid, "selection": selection, "bookmaker": BOOK,
             "price": quote.decimal_odds, "quoted_at": STAMP}])
    return quote


def evaluate(candidates, prices):
    """Evaluate with every leg attested at its given price."""
    quotes = {fid: verified(price, fid) for fid, price in prices.items()}
    return svc.evaluate_today(candidates, quotes)


# ------------------------------------------------------- band, both edges

def test_lower_boundary_publishes():
    out = evaluate([cand("a", 0.80)], {"a": 2.73})
    assert out["state"] == "available"
    assert out["reason"] == "qualified"
    assert [leg["fixture_id"] for leg in out["legs"]] == ["a"]


def test_upper_boundary_publishes():
    out = evaluate([cand("a", 0.80)], {"a": 5.86})
    assert out["state"] == "available"
    assert out["reason"] == "qualified"


def test_one_penny_below_the_band_is_refused():
    out = evaluate([cand("a", 0.80)], {"a": 2.72})
    assert out["state"] == "no_qualified_selection"
    assert out["reason"] == "odds_below_minimum"
    assert out["legs"] == []


def test_one_penny_above_the_band_is_refused():
    out = evaluate([cand("a", 0.80)], {"a": 5.87})
    assert out["state"] == "no_qualified_selection"
    assert out["reason"] == "odds_above_maximum"
    assert out["legs"] == []


def test_boundary_is_the_product_of_real_prices():
    """1.30 x 2.10 is exactly 2.73, and it publishes as two legs."""
    out = evaluate([cand("a", 0.80), cand("b", 0.75)],
                   {"a": 1.30, "b": 2.10})
    assert out["reason"] == "qualified"
    assert len(out["legs"]) == 2


# ------------------------------------------------------- subset search

def test_fewer_legs_win_when_they_fit():
    """A single qualifying price in band beats a two-leg combination."""
    out = evaluate([cand("a", 0.85), cand("b", 0.80), cand("c", 0.75)],
                   {"a": 3.00, "b": 1.80, "c": 1.70})
    assert out["reason"] == "qualified"
    assert [leg["fixture_id"] for leg in out["legs"]] == ["a"]


def test_a_subset_is_chosen_when_all_three_overshoot():
    """2.20 cubed is 10.65, far above the band; a pair at 4.84 is inside."""
    out = evaluate([cand("a", 0.80), cand("b", 0.78), cand("c", 0.76)],
                   {"a": 2.20, "b": 2.20, "c": 2.20})
    assert out["reason"] == "qualified"
    assert len(out["legs"]) == 2
    assert [leg["fixture_id"] for leg in out["legs"]] == ["a", "b"]


def test_strongest_combination_wins_within_a_size():
    out = evaluate([cand("a", 0.88), cand("b", 0.75)],
                   {"a": 3.00, "b": 3.50})
    assert out["reason"] == "qualified"
    assert [leg["fixture_id"] for leg in out["legs"]] == ["a"]


def test_selection_is_deterministic():
    first = evaluate([cand("a", 0.80), cand("b", 0.79), cand("c", 0.78)],
                     {"a": 2.00, "b": 2.00, "c": 2.00})
    second = evaluate([cand("a", 0.80), cand("b", 0.79), cand("c", 0.78)],
                      {"a": 2.00, "b": 2.00, "c": 2.00})
    assert first["legs"] == second["legs"]


# ------------------------------------------------------- reason codes

def test_no_fixtures_is_its_own_reason():
    out = svc.evaluate_today([], {})
    assert out["state"] == "no_qualified_selection"
    assert out["reason"] == "no_fixtures"
    assert out["candidates"] == []


def test_nothing_reaches_the_threshold_is_its_own_reason():
    out = svc.evaluate_today([cand("a", 0.60), cand("b", 0.55)], {})
    assert out["reason"] == "no_eligible_selections"
    # The strongest predictions still travel, so the card can explain itself.
    assert [c["fixture_id"] for c in out["candidates"]] == ["a", "b"]
    assert all(c["model_probability"] < 0.70 for c in out["candidates"])


def test_qualifying_selections_without_odds_are_their_own_reason():
    out = svc.evaluate_today([cand("a", 0.80)], {})
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"
    assert out["legs"] == []


def test_an_unverified_price_does_not_count_as_odds():
    """A quote the registry has never seen cannot price a leg."""
    out = svc.evaluate_today([cand("a", 0.80)],
                             {"a": odds.parse_quote(3.00, BOOK, STAMP)})
    assert out["reason"] == "no_verified_odds"


def test_mixed_band_miss_is_its_own_reason():
    """One price below the band and two above it: neither side alone."""
    out = evaluate([cand("a", 0.80), cand("b", 0.78), cand("c", 0.76)],
                   {"a": 2.50, "b": 2.50, "c": 2.50})
    assert out["reason"] == "no_accumulator_in_band"
    assert out["legs"] == []


def test_model_probability_is_never_turned_into_a_price():
    """0.80 implies 1.25 fair odds, which is below the band. No leg, no price."""
    out = svc.evaluate_today([cand("a", 0.80)], {})
    assert out["legs"] == []
    assert out["combined_odds"] is None
    assert out["reason"] == "no_verified_odds"


# ------------------------------------------------------- public shape

def test_candidates_never_carry_a_price_or_a_bookmaker():
    out = svc.evaluate_today([cand("a", 0.60)], {})
    for candidate in out["candidates"]:
        assert "quoted_odds" not in candidate
        assert "bookmaker" not in candidate
        assert "quoted_at" not in candidate


def test_combined_price_is_never_attached_when_qualified():
    out = evaluate([cand("a", 0.80)], {"a": 3.00})
    assert out["reason"] == "qualified"
    assert out["combined_odds"] is None


# ------------------------------------------------------- route coverage

def test_route_evaluates_every_supported_competition(client, empty_history, monkeypatch):
    """Fixtures from several competitions reach the same day's evaluation."""
    import serve

    def fake_fetch(key, competition, date_from=None, date_to=None):
        return [{
            "id": f"{competition}-1", "utcDate": "2026-11-26T15:00:00Z",
            "status": "SCHEDULED",
            "homeTeam": {"name": "Strong FC"}, "awayTeam": {"name": "Weak FC"},
            "score": {"fullTime": {"home": None, "away": None}},
            "stage": "REGULAR_SEASON",
        }]

    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches", fake_fetch)
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Strong FC": 2000.0, "Weak FC": 1200.0})

    body = client.get("/api/banker?date=2026-11-26").json()
    assert body["competitions_checked"] == len(serve._BANKER_COMPETITIONS)
    assert body["competitions_failed"] == 0
    assert body["evaluated"] == len(serve._BANKER_COMPETITIONS)
    # No odds provider is connected, so qualifying legs still cannot publish.
    assert body["reason"] == "no_verified_odds"
    assert body["legs"] == []


def test_one_failing_competition_does_not_blank_the_card(
        client, empty_history, monkeypatch):
    import serve

    def fake_fetch(key, competition, date_from=None, date_to=None):
        if competition == "SA":
            raise RuntimeError("429 Client Error: rate limited")
        return [{
            "id": f"{competition}-1", "utcDate": "2026-11-26T15:00:00Z",
            "status": "SCHEDULED",
            "homeTeam": {"name": "Strong FC"}, "awayTeam": {"name": "Weak FC"},
            "score": {"fullTime": {"home": None, "away": None}},
            "stage": "REGULAR_SEASON",
        }]

    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches", fake_fetch)
    monkeypatch.setattr(serve, "load_ratings",
                        lambda: {"Strong FC": 2000.0, "Weak FC": 1200.0})

    body = client.get("/api/banker?date=2026-11-26").json()
    assert body["competitions_failed"] == 1
    assert body["evaluated"] == len(serve._BANKER_COMPETITIONS) - 1
    # The card is driven by the five competitions that answered: qualifying
    # legs await verified odds, rather than the whole day being written off.
    assert body["reason"] == "no_verified_odds"
    assert body["reason"] != "fixtures_unavailable"


def test_total_upstream_failure_is_not_reported_as_no_fixtures(
        client, empty_history, monkeypatch):
    import serve

    def always_fails(*args, **kwargs):
        raise RuntimeError("429 Client Error: rate limited")

    monkeypatch.setattr(serve, "_api_key", lambda: "test-key")
    monkeypatch.setattr(serve, "fetch_matches", always_fails)

    body = client.get("/api/banker?date=2026-11-26").json()
    assert body["state"] == "unavailable"
    assert body["reason"] == "fixtures_unavailable"
    assert body["reason"] != "no_fixtures"


# ------------------------------------------------- pool truncation
# A ranking cut may bound the combinatorial search, never the single-leg check.
# Truncating first once hid a valid 3.00 price behind twelve 1.10 prices and
# then blamed the band, which was untrue.

def ranked_leg(fid, probability):
    return Leg(fid, "Home", "Away", "PL", "2026-11-26T15:00:00Z", "home_win", probability)


def test_a_single_below_the_ranking_cut_is_still_found():
    """Reviewer case: twelve 1.10 legs hide a 3.00 leg ranked thirteenth."""
    legs = [ranked_leg(f"f{i}", 0.95 - 0.01 * i) for i in range(12)]
    legs.append(ranked_leg("f12", 0.72))
    prices = {f"f{i}": Decimal("1.10") for i in range(12)}
    prices["f12"] = Decimal("3.00")

    chosen, reason = select_accumulator(legs, prices, Decimal("2.73"), Decimal("5.86"))
    assert reason == "qualified"
    assert [leg.fixture_id for leg in chosen] == ["f12"]


def test_the_hidden_single_reaches_the_public_payload():
    """The same case end to end, so the fix shows where it matters."""
    candidates = [cand(f"f{i}", 0.95 - 0.01 * i) for i in range(12)]
    candidates.append(cand("f12", 0.72))
    prices = {f"f{i}": 1.10 for i in range(12)}
    prices["f12"] = 3.00

    out = evaluate(candidates, prices)
    assert out["reason"] == "qualified"
    assert [leg["fixture_id"] for leg in out["legs"]] == ["f12"]
    assert out["combined_odds"] is None


def test_more_than_twelve_legs_still_forms_pairs():
    """Fourteen priced legs: the pool bounds combinations, not eligibility."""
    legs = [ranked_leg(f"g{i}", 0.90 - 0.005 * i) for i in range(14)]
    prices = {f"g{i}": Decimal("1.70") for i in range(14)}

    chosen, reason = select_accumulator(legs, prices, Decimal("2.73"), Decimal("5.86"))
    assert reason == "qualified"
    assert len(chosen) == 2


def test_fifteen_legs_that_cannot_reach_the_floor_say_below():
    legs = [ranked_leg(f"h{i}", 0.90) for i in range(15)]
    prices = {f"h{i}": Decimal("1.05") for i in range(15)}

    chosen, reason = select_accumulator(legs, prices, Decimal("2.73"), Decimal("5.86"))
    assert chosen == []
    assert reason == "odds_below_minimum"


def test_thirteen_legs_all_above_the_cap_say_above():
    legs = [ranked_leg(f"k{i}", 0.90) for i in range(13)]
    prices = {f"k{i}": Decimal("6.50") for i in range(13)}

    chosen, reason = select_accumulator(legs, prices, Decimal("2.73"), Decimal("5.86"))
    assert chosen == []
    assert reason == "odds_above_maximum"


def test_thirteen_legs_that_straddle_the_band_say_mixed():
    """2.50 alone is below and 2.50 x 2.50 is above, so neither side is true."""
    legs = [ranked_leg(f"m{i}", 0.90) for i in range(13)]
    prices = {f"m{i}": Decimal("2.50") for i in range(13)}

    chosen, reason = select_accumulator(legs, prices, Decimal("2.73"), Decimal("5.86"))
    assert chosen == []
    assert reason == "no_accumulator_in_band"
