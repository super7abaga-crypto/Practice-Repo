"""
Tests for the five CEO review corrections.

Prices here are SYNTHETIC TEST FIXTURES. The verified ones carry a fabricated
verification record purely to exercise the plumbing; none is a real quote.
"""

import pytest

import banker_odds as odds
import banker_records as rec
import banker_service as svc
from banker_selection import Candidate

STAMP = "2026-11-25T09:00:00Z"
BOOK = "Synthetic Test Book (not a real bookmaker)"


def cand(fid, p):
    return Candidate(fid, "Home", "Away", "PL", "2026-11-25T15:00:00Z",
                     {"home_win": p, "draw": (1 - p) * 0.4, "away_win": (1 - p) * 0.6})


def verified(price):
    """TEST ONLY: structurally valid quote carrying a verification record."""
    base = odds.parse_quote(price, BOOK, STAMP)
    return odds.Quote(decimal_odds=base.decimal_odds, bookmaker=base.bookmaker,
                      quoted_at=base.quoted_at, source="bookmaker",
                      provider_verified=True,
                      verification_method="provider_response", verified_at=STAMP)


def unverified(price):
    """TEST ONLY: labelled as a bookmaker price but never verified."""
    return odds.parse_quote(price, BOOK, STAMP)


# ---------------------------------------------------------------- correction 1

def test_independence_estimate_is_labelled_and_not_validated():
    out = svc.evaluate_today([cand("a", 0.80)], {"a": verified(2.50)})
    est = out["independence_estimate"]
    assert est["validated"] is False
    assert est["label"] == svc.INDEPENDENCE_LABEL
    assert "independen" in est["method"].lower()


def test_individual_model_probabilities_are_still_reported():
    out = svc.evaluate_today([cand("a", 0.80)], {"a": verified(2.50)})
    assert out["legs"][0]["model_probability"] == pytest.approx(0.80)


def test_no_bare_combined_probability_key_is_exposed():
    out = svc.evaluate_today([cand("a", 0.80)], {"a": verified(2.50)})
    assert "combined_model_probability" not in out


# ---------------------------------------------------------------- correction 2

def test_five_outcomes_are_distinct():
    day = [cand("a", 0.80)]
    assert svc.evaluate_today([])["reason"] == "no_fixtures"
    assert svc.evaluate_today([cand("a", 0.50)])["reason"] == "no_eligible_selections"
    assert svc.evaluate_today(day)["reason"] == "no_verified_odds"
    assert svc.evaluate_today(day, {"a": verified(1.50)})["reason"] == "odds_below_minimum"
    assert svc.evaluate_today(day, {"a": verified(2.50)})["reason"] == "qualified"
    assert svc.evaluate_today(day, {"a": verified(6.00)})["reason"] == "odds_above_maximum"


def test_below_and_above_are_never_merged():
    day = [cand("a", 0.80)]
    low = svc.evaluate_today(day, {"a": verified(1.50)})
    high = svc.evaluate_today(day, {"a": verified(6.00)})
    assert low["reason"] != high["reason"]
    assert low["state"] == high["state"] == "no_qualified_selection"


def test_missing_odds_is_never_reported_as_a_band_failure():
    out = svc.evaluate_today([cand("a", 0.80)])
    assert out["reason"] == "no_verified_odds"
    assert out["reason"] not in ("odds_below_minimum", "odds_above_maximum")
    assert out["combined_odds"] is None


def test_unverified_price_never_receives_a_band_verdict():
    """A price that would fail the band must still be reported as unverified."""
    out = svc.evaluate_today([cand("a", 0.80)], {"a": unverified(1.10)})
    assert out["reason"] == "no_verified_odds"
    assert out["state"] == "unavailable"


# ---------------------------------------------------------------- correction 3

def test_structure_and_authenticity_are_separate_checks():
    q = unverified(2.00)
    assert odds.is_structurally_valid(q) is True
    assert odds.is_provider_verified(q) is False


def test_verification_record_is_required_not_just_the_flag():
    base = odds.parse_quote(2.00, BOOK, STAMP)
    flag_only = odds.Quote(decimal_odds=base.decimal_odds, bookmaker=BOOK,
                           quoted_at=STAMP, provider_verified=True)
    assert odds.is_provider_verified(flag_only) is False


def test_unknown_verification_method_is_rejected():
    base = odds.parse_quote(2.00, BOOK, STAMP)
    wrong = odds.Quote(decimal_odds=base.decimal_odds, bookmaker=BOOK, quoted_at=STAMP,
                       provider_verified=True, verification_method="trust_me",
                       verified_at=STAMP)
    assert odds.is_provider_verified(wrong) is False


def test_publication_refuses_a_leg_without_a_verification_record():
    history = rec.empty_history()
    record = {
        "date": "2026-11-25", "published_at": "2026-11-25T09:05:00Z",
        "legs": [{"fixture_id": "a", "home_team": "H", "away_team": "A",
                  "competition": "PL", "kickoff_utc": "2026-11-25T15:00:00Z",
                  "selection": "home_win", "model_probability": 0.8,
                  "quoted_odds": 2.5, "bookmaker": BOOK, "quoted_at": STAMP}],
        "combined_odds": 2.5, "combined_model_probability": 0.8,
        "odds_verified": True, "settlement_events": [],
    }
    with pytest.raises(rec.RecordError, match="verification"):
        rec.append_publication(history, record)
