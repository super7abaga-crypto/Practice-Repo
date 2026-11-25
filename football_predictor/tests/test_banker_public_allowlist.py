"""
Public response allowlist guards.

Every fixture here is synthetic and NON-NULL: real price values, real bookmaker
labels, a raw provider blob and internal provenance all sit in the stored
record. That is deliberate. A test that passes because the quote map is empty
proves nothing, and this task exists precisely because empty quotes were
hiding an exposure that would appear on the first live fetch.

Prices are invented test data, not bookmaker quotes.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import banker_odds as odds
import banker_records as rec
import banker_service as svc
from banker_selection import Candidate
from support import attest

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


STAMP = "2026-11-25T09:00:00Z"
BOOK = "Synthetic Test Book (not a real bookmaker)"
PRICE = 2.63
FLAG = svc.COMBINED_ODDS_FLAG


def cand(fid, p):
    return Candidate(fid, "Home", "Away", "PL", "2026-11-25T15:00:00Z",
                     {"home_win": p, "draw": (1 - p) * 0.4,
                      "away_win": (1 - p) * 0.6})


def verified(price, fixture_id="a", selection="home_win"):
    """TEST ONLY: a quote recorded in the isolated registry."""
    base = odds.parse_quote(price, BOOK, STAMP)
    attest([{"fixture_id": fixture_id, "selection": selection,
             "bookmaker": BOOK, "price": base.decimal_odds,
             "quoted_at": STAMP}])
    return base


def loaded_record():
    """A valid attested record carrying every restricted kind of data."""
    leg = {
        "fixture_id": "a", "home_team": "Home", "away_team": "Away",
        "competition": "PL", "kickoff_utc": "2026-11-25T15:00:00Z",
        "selection": "home_win", "model_probability": 0.8,
        # the price and its attribution
        "quoted_odds": PRICE, "bookmaker": BOOK, "quoted_at": STAMP,
        # internal provenance that must never be published
        "signature": "deadbeefcafe", "key_id": "k1",
        "provider": "the-odds-api", "attestation": {"sig": "deadbeefcafe"},
        "raw": {"sport_key": "soccer_epl"},
    }
    return {
        "date": "2026-11-25", "published_at": "2026-11-25T09:05:00Z",
        "legs": [leg], "combined_odds": PRICE,
        "combined_model_probability": 0.8,
        "odds_verified": True, "settlement_events": [],
        "provider_response": {"bookmakers": [{"key": "leaky"}]},
        "signature": "deadbeefcafe", "key_id": "k1",
    }


def _keys(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _keys(item)


def _text(node):
    return json.dumps(node)


# --------------------------------------------------------- 1. individual prices

def test_individual_prices_never_appear_in_a_public_record(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    assert str(PRICE) not in text, "a quoted price reached the public record"
    assert "quoted_odds" not in text
    assert "quoted_at" not in text
    assert "price" not in set(_keys(out))


def test_individual_prices_never_appear_on_the_evaluated_path(monkeypatch):
    """The live evaluation path, with real prices that satisfy the band."""
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.evaluate_today(
        [cand("a", 0.80), cand("b", 0.75)],
        {"a": verified(1.50, "a"), "b": verified(1.80, "b")},
    )
    assert out["state"] == "available"
    for leg in out["legs"]:
        assert "quoted_odds" not in leg
        assert "bookmaker" not in leg
        assert "quoted_at" not in leg


# -------------------------------------------------------------- 2. bookmaker names

def test_bookmaker_names_never_appear(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    assert BOOK not in text
    assert "bookmaker" not in text


# ------------------------------------------------------------ 3. raw provider data

def test_raw_provider_payload_never_appears(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    for marker in ("provider_response", "bookmakers", "sport_key",
                   "the-odds-api", "raw"):
        assert marker not in text, f"raw provider structure leaked: {marker}"


# --------------------------------------------------- 4. signatures / provenance

def test_signatures_and_internal_provenance_never_appear(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    for marker in ("signature", "key_id", "attestation", "deadbeefcafe",
                   "provider_verified", "verification_method", "verified_at"):
        assert marker not in text, f"internal provenance leaked: {marker}"


# ------------------------------------------------- 5. combined withheld by default

def test_combined_odds_are_withheld_by_default(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    assert out["combined_odds"] is None


def test_evaluated_combined_odds_are_withheld_by_default(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.evaluate_today(
        [cand("a", 0.80), cand("b", 0.75)],
        {"a": verified(1.50, "a"), "b": verified(1.80, "b")},
    )
    assert out["state"] == "available"
    assert out["combined_odds"] is None


def test_performance_price_range_is_withheld_by_default(monkeypatch):
    """Withholding each price while publishing its range would defeat itself."""
    monkeypatch.delenv(FLAG, raising=False)
    perf = svc._public_performance(
        {"total_published": 1, "won": 0, "lost": 0, "void": 0, "pending": 1,
         "settled": 0, "win_rate": None, "odds_min": 2.10, "odds_max": 4.80,
         "longest_win_streak": 0, "longest_loss_streak": 0})
    assert perf["odds_min"] is None
    assert perf["odds_max"] is None
    assert perf["total_published"] == 1


# ------------------------------------------------ 6. the flag cannot bypass rules

def test_enabling_the_flag_publishes_only_the_combined_price(monkeypatch):
    """The flag governs exactly one field and cannot reintroduce any other."""
    monkeypatch.setenv(FLAG, "1")
    out = svc.serialise_record(loaded_record())
    assert out["combined_odds"] == PRICE
    text = _text(out)
    assert "quoted_odds" not in text
    assert BOOK not in text
    assert "signature" not in text
    assert "key_id" not in text
    assert "bookmaker" not in text


def test_restricted_fields_beat_the_allowlist():
    """Even a mistakenly widened allowlist cannot publish a restricted field."""
    widened = frozenset({"quoted_odds", "bookmaker", "price", "selection"})
    out = svc._project(
        {"quoted_odds": 2.5, "bookmaker": "X", "price": 2.5,
         "selection": "home_win"}, widened)
    assert out == {"selection": "home_win"}


def test_flag_does_not_change_which_restricted_fields_appear(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    off = set(_keys(svc.serialise_record(loaded_record())))
    monkeypatch.setenv(FLAG, "1")
    on = set(_keys(svc.serialise_record(loaded_record())))
    assert on == off, "the flag changed the public key set"


# --------------------------------------------- 7. no-verified-odds is unchanged

def test_missing_odds_still_report_no_verified_odds(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = svc.evaluate_today([cand("a", 0.80)])
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"
    assert out["combined_odds"] is None


def test_unverified_price_still_never_receives_a_band_verdict(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    quote = odds.parse_quote(1.10, BOOK, STAMP)   # never attested
    out = svc.evaluate_today([cand("a", 0.80)], {"a": quote})
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"


# ---------------------------------------- regression: a future field must fail

def test_serialiser_output_stays_inside_the_public_allowlist(monkeypatch):
    """Fails if a later edit adds any field the allowlist does not name."""
    monkeypatch.setenv(FLAG, "1")
    out = svc.serialise_record(loaded_record())
    assert set(out) <= svc.PUBLIC_RECORD_FIELDS, (
        f"unlisted public record field: {set(out) - svc.PUBLIC_RECORD_FIELDS}")
    for leg in out["legs"]:
        assert set(leg) <= svc.PUBLIC_LEG_FIELDS, (
            f"unlisted public leg field: {set(leg) - svc.PUBLIC_LEG_FIELDS}")


def test_public_route_contains_no_restricted_field(client, empty_history,
                                                  monkeypatch):
    """End to end: a served record exposes no restricted key anywhere."""
    monkeypatch.delenv(FLAG, raising=False)
    attest([{"fixture_id": "a", "selection": "home_win",
             "bookmaker": BOOK, "price": PRICE, "quoted_at": STAMP}])
    history = rec.empty_history()
    history["records"].append(loaded_record())
    empty_history.write_text(json.dumps(history))

    body = client.get("/api/banker").json()
    assert body["state"] == "available"
    leaked = set(_keys(body)) & set(svc.RESTRICTED_FIELDS)
    assert leaked == set(), f"restricted keys in the public response: {sorted(leaked)}"

    text = _text(body)
    assert BOOK not in text
    assert str(PRICE) not in text
    assert body["today"]["combined_odds"] is None
