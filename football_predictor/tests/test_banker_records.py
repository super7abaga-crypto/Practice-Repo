"""
Publication records, settlement and performance.

Prices in these fixtures are SYNTHETIC TEST VALUES. They exist to exercise the
record layer; they are not bookmaker quotes.
"""

import json

import pytest

import banker_records as rec


def leg(fixture_id, price="1.60", selection="home_win"):
    return {
        "fixture_id": str(fixture_id),
        "home_team": f"Home {fixture_id}",
        "away_team": f"Away {fixture_id}",
        "competition": "PL",
        "kickoff_utc": "2026-11-25T15:00:00Z",
        "selection": selection,
        "model_probability": 0.8,
        "quoted_odds": price,
        "bookmaker": "Synthetic Test Book (not a real bookmaker)",
        "quoted_at": "2026-11-25T09:00:00Z",
        # A bookmaker name proves nothing; publication needs a verification
        # record. These are SYNTHETIC TEST VALUES, not real quotes.
        "verification_method": "provider_response",
        "verified_at": "2026-11-25T09:00:05Z",
    }


def attest(legs):
    """TEST ONLY: record the legs in the verification registry.

    Publication requires an attestation that only a provider adapter could
    create in production; the test hook stands in for that adapter.
    """
    from support import attest
    attest([
        {"fixture_id": l["fixture_id"], "selection": l["selection"],
         "bookmaker": l["bookmaker"], "price": l["quoted_odds"],
         "quoted_at": l["quoted_at"]}
        for l in legs
    ])


def record(date="2026-11-25", combined=None, legs=None):
    """A publication whose combined price is the true product of its legs.

    `combined` may be overridden only to build deliberately inconsistent
    records for the price-integrity tests.
    """
    legs = legs if legs is not None else [leg(1), leg(2)]
    attest(legs)
    if combined is None:
        combined = float(rec.recompute_combined(legs))
    return {
        "date": date,
        "published_at": f"{date}T09:05:00Z",
        "legs": legs,
        "combined_odds": combined,
        "combined_model_probability": 0.64,
        "independence_assumption": True,
        "odds_verified": True,
        "settlement_events": [],
    }


def test_publication_is_stored_with_a_pending_settlement():
    history = rec.empty_history()
    rec.append_publication(history, record())
    assert len(history["records"]) == 1
    assert rec.settlement_status(history["records"][0]) == rec.PENDING


def test_publication_requires_verified_odds():
    history = rec.empty_history()
    bad = record()
    bad["odds_verified"] = False
    with pytest.raises(rec.RecordError, match="verified"):
        rec.append_publication(history, bad)


def test_publication_outside_the_band_is_refused():
    for price in ("1.99", "5.01"):
        with pytest.raises(rec.RecordError, match="outside"):
            rec.append_publication(rec.empty_history(),
                                   record(legs=[leg(1, price=price)]))


def test_publication_on_the_boundaries_is_allowed():
    for price in ("2.00", "5.00"):
        history = rec.empty_history()
        rec.append_publication(history, record(legs=[leg(1, price=price)]))
        assert history["records"][0]["combined_odds"] == float(price)


def test_leg_without_a_quoted_price_is_refused():
    bad = record()
    bad["legs"][0]["quoted_odds"] = None
    with pytest.raises(rec.RecordError, match="quoted price"):
        rec.append_publication(rec.empty_history(), bad)


def test_leg_without_bookmaker_or_timestamp_is_refused():
    bad = record()
    bad["legs"][0]["bookmaker"] = ""
    with pytest.raises(rec.RecordError, match="bookmaker"):
        rec.append_publication(rec.empty_history(), bad)


def test_duplicate_fixture_in_one_accumulator_is_refused():
    bad = record(legs=[leg(1), leg(1)])
    with pytest.raises(rec.RecordError, match="duplicate fixture"):
        rec.append_publication(rec.empty_history(), bad)


def test_unsupported_market_is_refused():
    bad = record(legs=[leg(1, selection="over_2_5")])
    with pytest.raises(rec.RecordError, match="unsupported market"):
        rec.append_publication(rec.empty_history(), bad)


def test_more_than_three_legs_is_refused():
    bad = record(legs=[leg(1), leg(2), leg(3), leg(4)])
    with pytest.raises(rec.RecordError, match="at most"):
        rec.append_publication(rec.empty_history(), bad)


def test_one_publication_per_date():
    history = rec.empty_history()
    rec.append_publication(history, record())
    with pytest.raises(rec.RecordError, match="already published"):
        rec.append_publication(history, record())


def test_won_settlement():
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.append_settlement(history, "2026-11-25",
                          {"at": "t", "leg_statuses": {"1": "won", "2": "won"}})
    assert rec.settlement_status(history["records"][0]) == rec.WON


def test_lost_settlement_when_one_leg_loses():
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.append_settlement(history, "2026-11-25",
                          {"at": "t", "leg_statuses": {"1": "won", "2": "lost"}})
    assert rec.settlement_status(history["records"][0]) == rec.LOST


def test_void_leg_voids_the_accumulator():
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.append_settlement(history, "2026-11-25",
                          {"at": "t", "leg_statuses": {"1": "won", "2": "void"}})
    assert rec.settlement_status(history["records"][0]) == rec.VOID


def test_partial_settlement_stays_pending():
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.append_settlement(history, "2026-11-25", {"at": "t", "leg_statuses": {"1": "won"}})
    assert rec.settlement_status(history["records"][0]) == rec.PENDING


def test_invalid_leg_status_is_refused():
    history = rec.empty_history()
    rec.append_publication(history, record())
    with pytest.raises(rec.RecordError, match="invalid leg status"):
        rec.append_settlement(history, "2026-11-25", {"leg_statuses": {"1": "maybe"}})


def test_settlement_for_unknown_fixture_is_refused():
    history = rec.empty_history()
    rec.append_publication(history, record())
    with pytest.raises(rec.RecordError, match="unknown fixtures"):
        rec.append_settlement(history, "2026-11-25", {"leg_statuses": {"999": "won"}})


def test_settlement_for_unpublished_date_is_refused():
    with pytest.raises(rec.RecordError, match="no publication"):
        rec.append_settlement(rec.empty_history(), "2026-01-01", {"leg_statuses": {"1": "won"}})


def test_settlement_never_rewrites_the_publication():
    """The frozen selection, probabilities and prices must survive settlement."""
    history = rec.empty_history()
    rec.append_publication(history, record())
    before = json.dumps(history["records"][0]["legs"], sort_keys=True)
    rec.append_settlement(history, "2026-11-25",
                          {"at": "t", "leg_statuses": {"1": "won", "2": "lost"}})
    after = json.dumps(history["records"][0]["legs"], sort_keys=True)
    assert before == after
    assert history["records"][0]["combined_odds"] == 2.56


def test_later_settlement_supersedes_earlier_without_deleting_it():
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.append_settlement(history, "2026-11-25", {"at": "t1", "leg_statuses": {"1": "pending"}})
    rec.append_settlement(history, "2026-11-25", {"at": "t2", "leg_statuses": {"1": "won", "2": "won"}})
    assert len(history["records"][0]["settlement_events"]) == 2
    assert rec.settlement_status(history["records"][0]) == rec.WON


def test_history_round_trips_through_disk(tmp_path):
    path = tmp_path / "banker_history.json"
    history = rec.empty_history()
    rec.append_publication(history, record())
    rec.save_history(path, history)
    assert rec.load_history(path)["records"][0]["date"] == "2026-11-25"


def test_missing_history_file_loads_empty(tmp_path):
    assert rec.load_history(tmp_path / "nope.json")["records"] == []


def test_corrupt_history_raises(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json")
    with pytest.raises(rec.RecordError):
        rec.load_history(path)


def test_performance_counts_and_rate():
    history = rec.empty_history()
    for i, date in enumerate(["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23"]):
        rec.append_publication(history, record(date=date))
    rec.append_settlement(history, "2026-11-20", {"leg_statuses": {"1": "won", "2": "won"}})
    rec.append_settlement(history, "2026-11-21", {"leg_statuses": {"1": "won", "2": "lost"}})
    rec.append_settlement(history, "2026-11-22", {"leg_statuses": {"1": "void", "2": "won"}})
    perf = rec.performance(history["records"])
    assert perf["total_published"] == 4
    assert perf["won"] == 1
    assert perf["lost"] == 1
    assert perf["void"] == 1
    assert perf["pending"] == 1
    assert perf["settled"] == 2
    assert perf["win_rate"] == 0.5


def test_performance_win_rate_is_none_without_settled_records():
    history = rec.empty_history()
    rec.append_publication(history, record())
    assert rec.performance(history["records"])["win_rate"] is None


def test_performance_streaks():
    history = rec.empty_history()
    dates = [f"2026-11-{d:02d}" for d in range(10, 16)]
    for date in dates:
        rec.append_publication(history, record(date=date))
    for date, outcome in zip(dates, ["won", "won", "lost", "lost", "lost", "won"]):
        rec.append_settlement(history, date, {"leg_statuses": {"1": outcome, "2": outcome}})
    perf = rec.performance(history["records"])
    assert perf["longest_win_streak"] == 2
    assert perf["longest_loss_streak"] == 3


def test_performance_odds_range():
    history = rec.empty_history()
    rec.append_publication(history, record(date="2026-11-20",
                                           legs=[leg(1, price="2.10")]))
    rec.append_publication(history, record(date="2026-11-21",
                                           legs=[leg(1, price="4.80")]))
    perf = rec.performance(history["records"])
    assert perf["odds_min"] == 2.10
    assert perf["odds_max"] == 4.80


# --------------------------------------------------------------------------
# Correction 2: the combined price must be the product of its own leg prices.
# --------------------------------------------------------------------------

def test_combined_price_equal_to_the_product_is_accepted():
    """Positive: 1.25 x 1.60 is exactly 2.00 under the published rounding."""
    history = rec.empty_history()
    legs = [leg(1, price="1.25"), leg(2, price="1.60")]
    rec.append_publication(history, record(legs=legs, combined=2.00))
    assert history["records"][0]["combined_odds"] == 2.00
    assert rec.recompute_combined(legs) == rec.canonical_price("2.00")


def test_combined_price_above_the_product_is_rejected():
    legs = [leg(1), leg(2)]  # 1.60 x 1.60 = 2.56
    with pytest.raises(rec.RecordError, match="does not match the product"):
        rec.append_publication(rec.empty_history(),
                               record(legs=legs, combined=2.60))


def test_combined_price_below_the_product_is_rejected():
    legs = [leg(1), leg(2)]  # 2.56
    with pytest.raises(rec.RecordError, match="does not match the product"):
        rec.append_publication(rec.empty_history(),
                               record(legs=legs, combined=2.00))


def test_combined_price_off_by_one_penny_is_rejected():
    legs = [leg(1), leg(2)]  # 2.56
    with pytest.raises(rec.RecordError, match="does not match the product"):
        rec.append_publication(rec.empty_history(),
                               record(legs=legs, combined=2.57))


def test_three_leg_product_is_verified_independently():
    """1.25 x 1.60 x 1.25 = 2.50, and a wrong total is still refused."""
    legs = [leg(1, price="1.25"), leg(2, price="1.60"), leg(3, price="1.25")]
    history = rec.empty_history()
    rec.append_publication(history, record(legs=legs, combined=2.50))
    assert history["records"][0]["combined_odds"] == 2.50
    with pytest.raises(rec.RecordError, match="does not match the product"):
        rec.append_publication(rec.empty_history(),
                               record(legs=legs, combined=2.51))


def test_a_total_cannot_vouch_for_itself():
    """The recomputation reads leg prices, never the supplied total."""
    legs = [leg(1, price="2.00"), leg(2, price="2.50")]
    assert rec.recompute_combined(legs) == rec.canonical_price("5.00")
    tampered = [leg(1, price="2.00"), leg(2, price="2.60")]
    assert rec.recompute_combined(tampered) == rec.canonical_price("5.20")


# --------------------------------------------------------------------------
# Correction 1: persisted records are revalidated before being served.
# --------------------------------------------------------------------------

def _forged(date="2026-11-24"):
    """A hand-written record: consistent, confident, and never attested."""
    return {
        "date": date,
        "published_at": f"{date}T09:05:00Z",
        "legs": [leg(7, price="2.60")],
        "combined_odds": 2.60,
        "combined_model_probability": 0.9,
        "odds_verified": True,
        "settlement_events": [],
    }


def test_revalidation_accepts_an_attested_record():
    ok, reason = rec.revalidate_stored_record(record())
    assert ok is True
    assert reason == ""


def test_revalidation_rejects_a_forged_historical_record():
    ok, reason = rec.revalidate_stored_record(_forged())
    assert ok is False
    assert "attestation" in reason


def test_revalidation_rejects_a_price_changed_after_attestation():
    """Attestation is content-bound, so editing the price breaks it."""
    published = record(legs=[leg(1, price="2.60")])
    assert rec.revalidate_stored_record(published)[0] is True
    published["legs"][0]["quoted_odds"] = 3.00
    published["combined_odds"] = 3.00
    ok, reason = rec.revalidate_stored_record(published)
    assert ok is False
    assert "attestation" in reason


def test_revalidation_rejects_a_tampered_combined_price():
    """Even a genuinely attested record must carry a truthful total."""
    published = record(legs=[leg(1), leg(2)])  # product 2.56
    published["combined_odds"] = 2.60
    ok, reason = rec.revalidate_stored_record(published)
    assert ok is False
    assert "does not match the product" in reason


def test_revalidation_rejects_a_record_missing_verified_flag():
    published = record()
    published["odds_verified"] = False
    ok, reason = rec.revalidate_stored_record(published)
    assert ok is False
    assert "verified" in reason


def test_revalidation_fails_closed_on_junk():
    for junk in (None, [], "not a record", 42):
        ok, _reason = rec.revalidate_stored_record(junk)
        assert ok is False


# --------------------------------------------------------------------------
# Restart policy: trust must not outlive the evidence for it.
# --------------------------------------------------------------------------

def _simulate_restart():
    """A fresh process: the attestation registry is empty again."""
    import banker_verification
    banker_verification.PRODUCTION_REGISTRY = banker_verification.AttestationRegistry()


def test_genuine_record_loses_trust_after_a_restart():
    """Fail closed across restarts: the registry does not survive, so trust does not.

    A record that was genuinely attested is still on disk, but after a restart
    nothing can re-establish that provenance, so it must stop being servable.
    """
    published = record()
    assert rec.revalidate_stored_record(published)[0] is True

    _simulate_restart()

    ok, reason = rec.revalidate_stored_record(published)
    assert ok is False
    assert "attestation" in reason


def test_persisted_history_is_withheld_not_served_after_a_restart(tmp_path):
    """The service must not serve pre-restart history as available."""
    import banker_service as svc

    history = rec.empty_history()
    rec.append_publication(history, record(date="2026-11-25"))
    path = tmp_path / "banker_history.json"
    rec.save_history(path, history)

    before = svc.build_payload(path, "2026-11-25")
    assert before["state"] == "available"
    assert before["quarantined_records"] == 0

    _simulate_restart()

    after = svc.build_payload(path, "2026-11-25")
    assert after["state"] != "available"
    assert after["today"] is None
    assert after["history"] == []
    assert after["quarantined_records"] == 1
    assert after["performance"]["total_published"] == 0


def test_restart_does_not_crash_on_a_corrupt_history_file(tmp_path):
    """A damaged history file is withheld, not fatal and not trusted."""
    import banker_service as svc

    path = tmp_path / "banker_history.json"
    path.write_text('{"records": [{"date": "2026-11-25"}]}')
    payload = svc.build_payload(path, "2026-11-25")
    assert payload["state"] != "available"
    assert payload["quarantined_records"] == 1
