"""
The quote trust boundary.

An external caller must not be able to make a fabricated price publishable by
asserting that it is verified. These tests attack that boundary directly.

Prices here are SYNTHETIC TEST FIXTURES, not bookmaker quotes.
"""

import pytest

import banker_odds as odds
import banker_records as rec
import banker_service as svc
import banker_verification as ver
from banker_selection import Candidate

BOOK = "Synthetic Test Book (not a real bookmaker)"
STAMP = "2026-11-25T09:00:00Z"


def cand(fid, p=0.80):
    return Candidate(fid, "Home", "Away", "PL", "2026-11-25T15:00:00Z",
                     {"home_win": p, "draw": (1 - p) * 0.4,
                      "away_win": (1 - p) * 0.6})


def attest(fid, selection, price):
    from support import attest as _attest
    _attest([{"fixture_id": fid, "selection": selection,
                             "bookmaker": BOOK, "price": price,
                             "quoted_at": STAMP}])


# ------------------------------------------------ the caller cannot self-verify

def test_quote_has_no_field_a_caller_could_set_to_claim_verification():
    q = odds.parse_quote(3.00, BOOK, STAMP)
    assert not hasattr(q, "provider_verified")
    assert not hasattr(q, "verification_method")
    assert not hasattr(q, "verified_at")


def test_caller_cannot_set_verification_by_constructing_a_quote():
    with pytest.raises(TypeError):
        odds.Quote(decimal_odds=odds.Decimal("3.00"), bookmaker=BOOK,
                   quoted_at=STAMP, provider_verified=True)


def test_fabricated_quote_is_not_verified():
    q = odds.parse_quote(3.00, BOOK, STAMP)
    assert ver.is_verified("a", "home_win", q.bookmaker,
                           q.decimal_odds, q.quoted_at) is False


def test_fabricated_quote_cannot_reach_available_state():
    q = odds.parse_quote(3.00, BOOK, STAMP)
    out = svc.evaluate_today([cand("a")], {"a": q})
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"


def test_module_exposes_no_adapter_token_or_register_function():
    assert not hasattr(ver, "register")
    assert not hasattr(ver, "_token")
    assert not hasattr(ver, "store")


# ------------------------------------------------- attestations are content-bound

def test_attestation_does_not_transfer_to_another_fixture():
    attest("a", "home_win", "3.00")
    q = odds.parse_quote(3.00, BOOK, STAMP)
    out = svc.evaluate_today([cand("b")], {"b": q})
    assert out["state"] == "unavailable"


def test_attestation_does_not_transfer_to_another_price():
    attest("a", "home_win", "3.00")
    tampered = odds.parse_quote(9.99, BOOK, STAMP)
    out = svc.evaluate_today([cand("a")], {"a": tampered})
    assert out["state"] == "unavailable"


def test_attestation_does_not_transfer_to_another_selection():
    attest("a", "home_win", "3.00")
    q = odds.parse_quote(3.00, BOOK, STAMP)
    assert ver.is_verified("a", "away_win", q.bookmaker,
                           q.decimal_odds, q.quoted_at) is False


def test_attested_quote_reaches_available_state():
    """Positive control: a genuine attestation does publish."""
    attest("a", "home_win", "3.00")
    q = odds.parse_quote(3.00, BOOK, STAMP)
    out = svc.evaluate_today([cand("a")], {"a": q})
    assert out["state"] == "available"
    assert out["reason"] == "qualified"


# ------------------------------------------------- records cannot self-attest

def _forged_record():
    return {
        "date": "2026-11-25", "published_at": "2026-11-25T09:05:00Z",
        "legs": [{
            "fixture_id": "a", "home_team": "H", "away_team": "A",
            "competition": "PL", "kickoff_utc": "2026-11-25T15:00:00Z",
            "selection": "home_win", "model_probability": 0.8,
            "quoted_odds": 3.0, "bookmaker": BOOK, "quoted_at": STAMP,
            # Fields a caller might hope are trusted:
            "verification_method": "provider_response",
            "verified_at": STAMP,
        }],
        "combined_odds": 3.0, "combined_model_probability": 0.8,
        "odds_verified": True, "settlement_events": [],
    }


def test_record_verification_fields_are_ignored():
    history = rec.empty_history()
    with pytest.raises(rec.RecordError, match="attestation"):
        rec.append_publication(history, _forged_record())


def test_record_with_matching_attestation_is_accepted():
    attest("a", "home_win", "3.00")
    history = rec.empty_history()
    rec.append_publication(history, _forged_record())
    assert len(history["records"]) == 1


def test_forged_record_cannot_borrow_another_fixtures_attestation():
    attest("b", "home_win", "3.00")
    history = rec.empty_history()
    with pytest.raises(rec.RecordError, match="attestation"):
        rec.append_publication(history, _forged_record())


def test_production_module_exposes_no_test_registration():
    """No test hook, no flag, no debug entry point in runtime code."""
    for name in ("register_for_tests", "clear_for_tests", "_TEST_FLAG",
                 "_build", "register"):
        assert not hasattr(ver, name), f"production module exposes {name}"


def test_environment_flag_cannot_enable_test_registration(monkeypatch):
    """Setting the old flag achieves nothing: the handling is gone."""
    monkeypatch.setenv("BANKER_TEST_VERIFICATION", "1")
    assert not hasattr(ver, "register_for_tests")
    assert ver.PRODUCTION_REGISTRY.is_verified(
        "a", "home_win", BOOK, "3.00", STAMP) is False


def test_a_fresh_registry_is_empty():
    assert len(ver.AttestationRegistry()) == 0


def test_registries_are_independent_of_one_another():
    """Seeding one registry cannot influence another or the application."""
    other = ver.AttestationRegistry()
    other.attest([{"fixture_id": "a", "selection": "home_win",
                   "bookmaker": BOOK, "price": "3.00", "quoted_at": STAMP}])
    assert other.is_verified("a", "home_win", BOOK, "3.00", STAMP) is True
    assert ver.PRODUCTION_REGISTRY.is_verified(
        "a", "home_win", BOOK, "3.00", STAMP) is False
