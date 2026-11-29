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
PRICE = 3.00
#: The environment variable this PR used to expose. It no longer exists in the
#: module; the name survives here only so tests can prove that setting it, to
#: any value, changes nothing.
LEGACY_FLAG = "BANKER_PUBLISH_COMBINED_ODDS"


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
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    assert str(PRICE) not in text, "a quoted price reached the public record"
    assert "quoted_odds" not in text
    assert "quoted_at" not in text
    assert "price" not in set(_keys(out))


def test_individual_prices_never_appear_on_the_evaluated_path(monkeypatch):
    """The live evaluation path, with real prices that satisfy the band."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.evaluate_today(
        [cand("a", 0.80), cand("b", 0.75)],
        {"a": verified(1.55, "a"), "b": verified(1.80, "b")},
    )
    assert out["state"] == "available"
    for leg in out["legs"]:
        assert "quoted_odds" not in leg
        assert "bookmaker" not in leg
        assert "quoted_at" not in leg


# -------------------------------------------------------------- 2. bookmaker names

def test_bookmaker_names_never_appear(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    assert BOOK not in text
    assert "bookmaker" not in text


# ------------------------------------------------------------ 3. raw provider data

def test_raw_provider_payload_never_appears(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    for marker in ("provider_response", "bookmakers", "sport_key",
                   "the-odds-api", "raw"):
        assert marker not in text, f"raw provider structure leaked: {marker}"


# --------------------------------------------------- 4. signatures / provenance

def test_signatures_and_internal_provenance_never_appear(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    text = _text(out)
    for marker in ("signature", "key_id", "attestation", "deadbeefcafe",
                   "provider_verified", "verification_method", "verified_at"):
        assert marker not in text, f"internal provenance leaked: {marker}"


# ------------------------------------------------- 5. combined withheld by default

def test_combined_odds_never_appear_in_a_public_record(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.serialise_record(loaded_record())
    assert "combined_odds" not in out


def test_evaluated_combined_odds_are_withheld_by_default(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.evaluate_today(
        [cand("a", 0.80), cand("b", 0.75)],
        {"a": verified(1.55, "a"), "b": verified(1.80, "b")},
    )
    assert out["state"] == "available"
    assert out["combined_odds"] is None


def test_performance_price_range_is_never_published(monkeypatch):
    """Withholding each price while publishing its range would defeat itself."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    perf = svc._public_performance(
        {"total_published": 1, "won": 0, "lost": 0, "void": 0, "pending": 1,
         "settled": 0, "win_rate": None, "odds_min": 2.10, "odds_max": 4.80,
         "longest_win_streak": 0, "longest_loss_streak": 0})
    assert "odds_min" not in perf
    assert "odds_max" not in perf
    assert perf["total_published"] == 1


# ------------------------------- 6. no environment setting can publish a price

def test_the_publication_mechanism_is_gone():
    """A default-off switch was still a switch. It no longer exists."""
    assert not hasattr(svc, "COMBINED_ODDS_FLAG")
    assert not hasattr(svc, "combined_odds_publishable")
    assert "combined_odds" not in svc.PUBLIC_RECORD_FIELDS
    assert "combined_odds" not in svc.PUBLIC_PAYLOAD_FIELDS
    assert "odds_min" not in svc.PUBLIC_PERFORMANCE_FIELDS
    assert "odds_max" not in svc.PUBLIC_PERFORMANCE_FIELDS
    for field in ("combined_odds", "odds_min", "odds_max"):
        assert field in svc.RESTRICTED_FIELDS


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", "On",
                                   " true ", "anything", "0", ""])
def test_legacy_flag_cannot_expose_combined_odds(monkeypatch, value):
    """Setting the old variable to any value, truthy or not, changes nothing."""
    monkeypatch.setenv(LEGACY_FLAG, value)
    out = svc.serialise_record(loaded_record())
    assert "combined_odds" not in out
    perf = svc._public_performance(
        {"total_published": 1, "won": 1, "lost": 0, "void": 0, "pending": 0,
         "settled": 1, "win_rate": 1.0, "odds_min": 2.10, "odds_max": 4.80,
         "longest_win_streak": 1, "longest_loss_streak": 0})
    assert "odds_min" not in perf and "odds_max" not in perf


@pytest.mark.parametrize("value", ["1", "true", "yes", "on"])
def test_legacy_flag_cannot_expose_combined_odds_on_the_live_route(
        client, empty_history, monkeypatch, value):
    """End to end, with the variable set before the request is served."""
    monkeypatch.setenv(LEGACY_FLAG, value)
    attest([{"fixture_id": "a", "selection": "home_win",
             "bookmaker": BOOK, "price": PRICE, "quoted_at": STAMP}])
    history = rec.empty_history()
    history["records"].append(loaded_record())
    empty_history.write_text(json.dumps(history))

    body = client.get("/api/banker?date=2026-11-25").json()
    assert body["state"] == "available"
    assert "combined_odds" not in body["today"]
    assert "odds_min" not in body["performance"]
    assert "odds_max" not in body["performance"]
    assert set(_keys(body)) & set(svc.RESTRICTED_FIELDS) == set()


def test_restricted_fields_beat_the_allowlist():
    """Even a mistakenly widened allowlist cannot publish a restricted field."""
    widened = frozenset({"quoted_odds", "bookmaker", "price", "selection"})
    out = svc._project(
        {"quoted_odds": 3.0, "bookmaker": "X", "price": 3.0,
         "selection": "home_win"}, widened)
    assert out == {"selection": "home_win"}


def test_legacy_flag_does_not_change_the_public_key_set(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    off = set(_keys(svc.serialise_record(loaded_record())))
    monkeypatch.setenv(LEGACY_FLAG, "1")
    on = set(_keys(svc.serialise_record(loaded_record())))
    assert on == off, "the environment changed the public key set"


# --------------------------------------------- 7. no-verified-odds is unchanged

def test_missing_odds_still_report_no_verified_odds(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    out = svc.evaluate_today([cand("a", 0.80)])
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"
    assert out["combined_odds"] is None


def test_unverified_price_still_never_receives_a_band_verdict(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    quote = odds.parse_quote(1.10, BOOK, STAMP)   # never attested
    out = svc.evaluate_today([cand("a", 0.80)], {"a": quote})
    assert out["state"] == "unavailable"
    assert out["reason"] == "no_verified_odds"


# ---------------------------------------- regression: a future field must fail

def test_serialiser_output_stays_inside_the_public_allowlist(monkeypatch):
    """Fails if a later edit adds any field the allowlist does not name."""
    monkeypatch.setenv(LEGACY_FLAG, "1")
    out = svc.serialise_record(loaded_record())
    assert set(out) <= svc.PUBLIC_RECORD_FIELDS, (
        f"unlisted public record field: {set(out) - svc.PUBLIC_RECORD_FIELDS}")
    for leg in out["legs"]:
        assert set(leg) <= svc.PUBLIC_LEG_FIELDS, (
            f"unlisted public leg field: {set(leg) - svc.PUBLIC_LEG_FIELDS}")


def test_public_route_contains_no_restricted_field(client, empty_history,
                                                  monkeypatch):
    """End to end: a served record exposes no restricted key anywhere."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    attest([{"fixture_id": "a", "selection": "home_win",
             "bookmaker": BOOK, "price": PRICE, "quoted_at": STAMP}])
    history = rec.empty_history()
    history["records"].append(loaded_record())
    empty_history.write_text(json.dumps(history))

    body = client.get("/api/banker?date=2026-11-25").json()
    assert body["state"] == "available"
    leaked = set(_keys(body)) & set(svc.RESTRICTED_FIELDS)
    assert leaked == set(), f"restricted keys in the public response: {sorted(leaked)}"

    text = _text(body)
    assert BOOK not in text
    assert str(PRICE) not in text
    assert "combined_odds" not in body["today"]


# ------------------------------------------- 8. settlement event allowlist

def attested_record(prices=(1.55, 1.80)):
    """A valid, attested two-leg record with no settlement yet."""
    legs = []
    for idx, price in enumerate(prices, start=1):
        fid = str(idx)
        quote = odds.parse_quote(price, BOOK, STAMP)
        attest([{"fixture_id": fid, "selection": "home_win",
                 "bookmaker": BOOK, "price": quote.decimal_odds,
                 "quoted_at": STAMP}])
        legs.append({
            "fixture_id": fid, "home_team": f"Home{idx}",
            "away_team": f"Away{idx}", "competition": "PL",
            "kickoff_utc": "2026-11-25T15:00:00Z", "selection": "home_win",
            "model_probability": 0.8, "quoted_odds": float(quote.decimal_odds),
            "bookmaker": BOOK, "quoted_at": STAMP,
        })
    combined = 1.0
    for leg in legs:
        combined *= leg["quoted_odds"]
    return {
        "date": "2026-11-25", "published_at": "2026-11-25T09:05:00Z",
        "legs": legs, "combined_odds": round(combined, 2),
        "combined_model_probability": 0.64,
        "odds_verified": True, "settlement_events": [],
    }


def test_legitimate_settlement_history_is_preserved(monkeypatch):
    """Settlement still settles: status, history and performance are intact."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    history = rec.empty_history()
    history["records"].append(attested_record())
    rec.append_settlement(history, "2026-11-25",
                          {"at": "2026-11-25T18:00:00Z",
                           "leg_statuses": {"1": "won", "2": "won"}})
    stored = history["records"][0]

    assert rec.settlement_status(stored) == "won"
    assert rec.performance([stored])["won"] == 1
    out = svc.serialise_record(stored)
    assert out["status"] == "won"
    assert out["settlement_events"] == [
        {"leg_statuses": {"1": "won", "2": "won"},
         "at": "2026-11-25T18:00:00Z"}]


def test_void_and_lost_settlements_still_work(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    for statuses, expected in ((({"1": "won", "2": "void"}), "void"),
                               (({"1": "lost", "2": "won"}), "lost")):
        history = rec.empty_history()
        history["records"].append(attested_record())
        rec.append_settlement(history, "2026-11-25",
                              {"leg_statuses": statuses})
        assert svc.serialise_record(history["records"][0])["status"] == expected


@pytest.mark.parametrize("extra", [
    {"quoted_odds": PRICE},
    {"bookmaker": BOOK},
    {"price": PRICE},
    {"provider_response": {"bookmakers": [{"key": "leaky"}]}},
    {"signature": "deadbeefcafe"},
    {"key_id": "k1"},
    {"nested": {"deep": {"price": PRICE}}},
])
def test_settlement_event_rejects_unknown_fields(extra):
    """The write boundary refuses anything outside the event schema."""
    history = rec.empty_history()
    history["records"].append(attested_record())
    with pytest.raises(rec.RecordError, match="unknown settlement event fields"):
        rec.append_settlement(history, "2026-11-25",
                              {"leg_statuses": {"1": "won"}, **extra})


def test_settlement_event_rejects_invalid_status_and_unknown_fixture():
    history = rec.empty_history()
    history["records"].append(attested_record())
    with pytest.raises(rec.RecordError, match="invalid leg status"):
        rec.append_settlement(history, "2026-11-25",
                              {"leg_statuses": {"1": "maybe"}})
    with pytest.raises(rec.RecordError, match="unknown fixtures"):
        rec.append_settlement(history, "2026-11-25",
                              {"leg_statuses": {"999": "won"}})


def test_malicious_stored_settlement_event_cannot_reach_the_public_api(
        monkeypatch):
    """Storage is untrusted on the way out, even if the write boundary was
    bypassed by editing history by hand."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    record = attested_record()
    record["settlement_events"] = [{
        "at": "2026-11-25T18:00:00Z",
        "leg_statuses": {"1": "won", "2": "lost"},
        "quoted_odds": PRICE, "bookmaker": BOOK,
        "provider_response": {"bookmakers": [{"key": "leaky"}]},
        "signature": "deadbeefcafe", "key_id": "k1",
        "nested": {"deep": {"price": PRICE, "bookmaker": BOOK}},
    }]
    out = svc.serialise_record(record)
    text = _text(out)

    assert BOOK not in text
    assert str(PRICE) not in text
    assert "deadbeefcafe" not in text
    assert set(_keys(out)) & set(svc.RESTRICTED_FIELDS) == set()
    # the legitimate part of the event survives untouched
    assert out["settlement_events"] == [
        {"leg_statuses": {"1": "won", "2": "lost"},
         "at": "2026-11-25T18:00:00Z"}]
    assert out["status"] == "lost"


def test_nested_data_cannot_bypass_the_allowlist(monkeypatch):
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    record = attested_record()
    record["settlement_events"] = [
        {"leg_statuses": {"1": {"status": "won", "price": PRICE}}},
        {"leg_statuses": "not-a-mapping"},
        {"leg_statuses": {"2": "won"}, "extra": {"a": 1}},
        "not-an-object",
    ]
    out = svc.serialise_record(record)
    text = _text(out)

    assert str(PRICE) not in text
    assert "extra" not in text
    assert out["settlement_events"] == [{"leg_statuses": {"2": "won"}}]


def test_corrupt_settlement_history_does_not_break_the_endpoint(
        client, empty_history, monkeypatch):
    """Corrupt history is skipped, never raised into the request path."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    record = attested_record()
    record["settlement_events"] = ["junk", {"leg_statuses": None},
                                   {"leg_statuses": ["x"]}, 42]
    history = rec.empty_history()
    history["records"].append(record)
    empty_history.write_text(json.dumps(history))

    response = client.get("/api/banker?date=2026-11-25")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "available"
    assert body["today"]["settlement_events"] == []
    assert body["today"]["status"] == "pending"


def test_public_route_withholds_restricted_data_inside_settlement_events(
        client, empty_history, monkeypatch):
    """End to end: a stored record with a malicious settlement event."""
    monkeypatch.delenv(LEGACY_FLAG, raising=False)
    record = attested_record()
    record["settlement_events"] = [{
        "at": "2026-11-25T18:00:00Z",
        "leg_statuses": {"1": "won", "2": "won", "999": "won"},
        "quoted_odds": PRICE, "bookmaker": BOOK,
        "provider_response": {"bookmakers": [{"key": "leaky"}]},
        "signature": "deadbeefcafe", "key_id": "k1",
        "nested": {"a": {"b": {"price": PRICE}}},
    }]
    history = rec.empty_history()
    history["records"].append(record)
    empty_history.write_text(json.dumps(history))

    body = client.get("/api/banker?date=2026-11-25").json()
    text = json.dumps(body)

    assert body["state"] == "available"
    assert set(_keys(body)) & set(svc.RESTRICTED_FIELDS) == set()
    assert BOOK not in text
    assert str(PRICE) not in text
    assert "deadbeefcafe" not in text
    assert "bookmakers" not in text

    event = body["today"]["settlement_events"][0]
    assert set(event) <= {"at", "leg_statuses"}
    assert event["leg_statuses"] == {"1": "won", "2": "won"}   # 999 dropped
    assert body["today"]["status"] == "won"
