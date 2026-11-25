"""
Orchestration for Banker Of The Day.

Composes selection, odds validation and records into the single payload the
interface renders. Every outcome names the actual obstacle:

    available              - published record, or a qualified accumulator
    no_qualified_selection - rules ran; nothing eligible, or verified odds
                             outside 2.00-5.00 (below / above reported apart)
    unavailable            - required data missing: no fixtures, incomplete
                             predictions, or no provider-verified quotes

Ordering matters. Provider verification is checked BEFORE the band, so an
unauthenticated number never receives a band verdict. Missing odds are reported
as missing, never as a failed band check.
"""

import os

import banker_verification
from banker_odds import (
    OddsUnavailable,
    band_status,
    combined_odds,
)
from banker_records import (
    LEG_STATUSES,
    load_history,
    performance,
    revalidate_stored_record,
    settlement_status,
)
from banker_selection import (
    MAX_LEGS,
    REASON_NO_FIXTURES,
    REASON_QUALIFIED,
    THRESHOLD,
    combined_model_probability,
    select_legs,
)

STATE_AVAILABLE = "available"
STATE_NO_SELECTION = "no_qualified_selection"
STATE_UNAVAILABLE = "unavailable"

REASON_PUBLISHED = "published"
REASON_QUALIFIED = REASON_QUALIFIED
REASON_NO_FIXTURES = REASON_NO_FIXTURES
REASON_NO_ELIGIBLE = "no_eligible_selections"
REASON_NO_VERIFIED_ODDS = "no_verified_odds"
REASON_ODDS_BELOW = "odds_below_minimum"
REASON_ODDS_ABOVE = "odds_above_maximum"
REASON_FIXTURES_UNAVAILABLE = "fixtures_unavailable"
REASON_INCOMPLETE_PREDICTION = "incomplete_prediction"

#: The independence product is an analytical estimate, not a win probability.
INDEPENDENCE_LABEL = "unvalidated independence-based estimate"

#: ---------------------------------------------------------------- public shape
#: The public API is an allowlist, not a denylist. A field that is not named
#: below cannot be published, so a future edit cannot leak by forgetting to
#: strip something. Everything the interface needs is here; nothing else is.
PUBLIC_LEG_FIELDS = frozenset({
    "fixture_id", "home_team", "away_team", "competition",
    "kickoff_utc", "selection", "model_probability",
})

PUBLIC_RECORD_FIELDS = frozenset({
    "date", "published_at", "status", "legs",
    "combined_odds", "independence_estimate", "settlement_events",
})

#: A settlement event is stored, caller-supplied data that is later published,
#: so it gets its own schema rather than riding on the record's. Only a
#: timestamp and a mapping of known fixtures to permitted statuses may appear.
PUBLIC_SETTLEMENT_EVENT_FIELDS = frozenset({"at", "leg_statuses"})

PUBLIC_PERFORMANCE_FIELDS = frozenset({
    "total_published", "won", "lost", "void", "pending", "settled",
    "win_rate", "odds_min", "odds_max",
    "longest_win_streak", "longest_loss_streak",
})

PUBLIC_PAYLOAD_FIELDS = frozenset({
    "date", "state", "reason", "detail", "today",
    "history", "performance", "quarantined_records",
    "legs", "evaluated", "eligible", "threshold", "max_legs",
    "combined_odds", "independence_estimate",
})

#: Fields that may never appear in a public response, whatever any flag,
#: environment variable or later refactor says. Applied AFTER every other
#: decision, so no flag can reintroduce one.
RESTRICTED_FIELDS = frozenset({
    "quoted_odds", "quoted_at", "bookmaker", "bookmakers",
    "price", "prices", "decimal_odds", "odds",
    "signature", "signatures", "key_id",
    "provider", "provider_response", "attestation", "attestations",
    "raw", "source", "verification_method", "verified_at", "provider_verified",
})

#: Publishing the combined accumulator price needs written provider
#: clarification and CEO approval. Off unless an operator turns it on, and read
#: per call so it can never be frozen at import time.
COMBINED_ODDS_FLAG = "BANKER_PUBLISH_COMBINED_ODDS"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def combined_odds_publishable() -> bool:
    """Whether the combined price may be published. Default: no."""
    return os.environ.get(COMBINED_ODDS_FLAG, "").strip().lower() in _TRUTHY


SETTLEMENT_STATUSES = frozenset(LEG_STATUSES)


def _public_settlement_events(events, known_fixtures) -> list:
    """Settlement history, rebuilt from validated scalars only.

    Events arrive from storage, which may have been hand-edited, so they are
    untrusted on the way out. An event contributes at most a string timestamp
    and a mapping of known fixture ids to permitted statuses; every other field,
    and anything nested, is dropped. Because the output is rebuilt rather than
    filtered, no depth of nesting can carry a price, a bookmaker name or a
    provider object to the client.
    """
    clean = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        leg_statuses = event.get("leg_statuses")
        if not isinstance(leg_statuses, dict):
            continue
        allowed = {}
        for fixture_id, status in leg_statuses.items():
            if not isinstance(fixture_id, str) or not isinstance(status, str):
                continue
            if fixture_id not in known_fixtures:
                continue
            if status not in SETTLEMENT_STATUSES:
                continue
            allowed[fixture_id] = status
        if not allowed:
            continue
        view = {"leg_statuses": allowed}
        at = event.get("at")
        if isinstance(at, str):
            view["at"] = at
        clean.append(_project(view, PUBLIC_SETTLEMENT_EVENT_FIELDS))
    return clean


def _public_performance(perf) -> dict:
    """The performance block, with price aggregates withheld by default.

    `odds_min` and `odds_max` are combined accumulator prices in aggregate.
    Withholding each record's price while publishing its range would defeat the
    point of withholding, so both follow the same flag.
    """
    view = _project(perf, PUBLIC_PERFORMANCE_FIELDS)
    if not combined_odds_publishable():
        view["odds_min"] = None
        view["odds_max"] = None
    return view


def _project(fields, allowed):
    """Keep only allowed keys, and never a restricted one.

    The restricted set wins over the allowlist on purpose: adding a name to an
    allowlist by mistake still cannot publish a price, a bookmaker or a
    signature.
    """
    return {
        key: value
        for key, value in fields.items()
        if key in allowed and key not in RESTRICTED_FIELDS
    }


def independence_estimate(legs) -> dict:
    """The independence product, labelled for what it is.

    Multiplying leg probabilities assumes the legs are independent. That
    assumption is unverified for any given day, so the result is an analytical
    estimate and must never be presented as a validated chance of winning.
    """
    return {
        "value": combined_model_probability(legs),
        "label": INDEPENDENCE_LABEL,
        "method": "product of individual model probabilities, assuming independence",
        "validated": False,
    }


def partition_history(records, verifier=None):
    """Split stored records into provenance-confirmed and withheld.

    Reading a record from disk is not the same as trusting it. Each record is
    revalidated, including re-attestation of every leg, before it may appear as
    published. Anything that cannot re-establish provenance is withheld and
    only counted, so a forged entry cannot be laundered into the public record
    and cannot silently disappear either.
    """
    confirmed, withheld = [], 0
    for record in records or []:
        ok, _reason = revalidate_stored_record(record, verifier=verifier)
        if ok:
            confirmed.append(record)
        else:
            withheld += 1
    return confirmed, withheld


def published_for(history, date):
    """The frozen publication for a date, if one exists."""
    for record in history.get("records", []):
        if record.get("date") == date:
            return record
    return None


def serialise_record(record) -> dict:
    """Shape a stored record for the interface, with derived status.

    The stored record is data, not a public document. It carries quoted prices,
    bookmaker names and timestamps; none of them leaves this function. The
    combined price is published only when the flag allows it, and the result is
    projected through the allowlist afterwards so a mistake here cannot leak.
    """
    view = {
        "date": record["date"],
        "published_at": record.get("published_at"),
        "status": settlement_status(record),
        "legs": [_project(leg, PUBLIC_LEG_FIELDS) for leg in record["legs"]],
        "combined_odds": (record["combined_odds"]
                          if combined_odds_publishable() else None),
        "independence_estimate": independence_estimate_from_record(record),
        "settlement_events": _public_settlement_events(
            record.get("settlement_events", []),
            {leg["fixture_id"] for leg in record["legs"]},
        ),
    }
    return _project(view, PUBLIC_RECORD_FIELDS)


def independence_estimate_from_record(record) -> dict | None:
    """Rebuild the labelled estimate from a stored record, if present."""
    value = record.get("combined_model_probability")
    if value is None:
        return None
    return {
        "value": value,
        "label": INDEPENDENCE_LABEL,
        "method": "product of individual model probabilities, assuming independence",
        "validated": False,
    }


def _legs_payload(legs):
    return [
        {
            "fixture_id": leg.fixture_id,
            "home_team": leg.home_team,
            "away_team": leg.away_team,
            "competition": leg.competition,
            "kickoff_utc": leg.kickoff_utc,
            "selection": leg.selection,
            "model_probability": leg.model_probability,
        }
        for leg in legs
    ]


def evaluate_today(candidates, quotes_by_fixture=None, threshold=THRESHOLD,
                   max_legs=MAX_LEGS, min_legs=1, verifier=None) -> dict:
    """Run the rules and the odds gate for one day.

    `quotes_by_fixture` maps fixture_id -> banker_odds.Quote. No provider client
    exists in Phase C1, so it is empty and a model-qualified accumulator reports
    as unavailable rather than being dressed up as publishable.
    """
    quotes_by_fixture = quotes_by_fixture or {}
    result = select_legs(candidates, threshold=threshold, max_legs=max_legs,
                         min_legs=min_legs)

    base = {
        "evaluated": result.evaluated,
        "eligible": result.eligible,
        "threshold": threshold,
        "max_legs": max_legs,
        "legs": [],
        "combined_odds": None,
        "independence_estimate": None,
    }

    if not result.qualified:
        # An empty calendar is a determinable answer ("nothing on"), not missing
        # data, so it is a no-selection day rather than an unavailable one.
        base.update({"state": STATE_NO_SELECTION, "reason": result.reason})
        return base

    legs = _legs_payload(result.legs)
    base["legs"] = legs
    base["independence_estimate"] = independence_estimate(result.legs)

    quotes = [quotes_by_fixture.get(leg.fixture_id) for leg in result.legs]

    # 1. Presence. A missing price is missing, not "out of band".
    if any(quote is None for quote in quotes):
        base.update({"state": STATE_UNAVAILABLE, "reason": REASON_NO_VERIFIED_ODDS,
                     "detail": "no quote available for at least one leg"})
        return base

    # 2. Authenticity, checked BEFORE any band judgement. This consults the
    #    verification registry, never the quote object: a caller can build a
    #    Quote with any fields it likes and none of that is evidence.
    verify = verifier or banker_verification.is_verified
    unverified = [
        leg.fixture_id
        for leg, quote in zip(result.legs, quotes)
        if not verify(
            leg.fixture_id, leg.selection, quote.bookmaker,
            quote.decimal_odds, quote.quoted_at,
        )
    ]
    if unverified:
        base.update({
            "state": STATE_UNAVAILABLE, "reason": REASON_NO_VERIFIED_ODDS,
            "detail": f"{len(unverified)} of {len(quotes)} quotes are not "
                      "attested by a provider adapter",
        })
        return base

    # 3. Arithmetic on real prices.
    try:
        combined = combined_odds(quotes)
    except OddsUnavailable:
        # The exception text can quote the offending value, and `detail` is
        # public, so the message is fixed rather than interpolated.
        base.update({"state": STATE_UNAVAILABLE, "reason": REASON_NO_VERIFIED_ODDS,
                     "detail": "quotes are present but are not usable decimal prices"})
        return base

    if combined_odds_publishable():
        base["combined_odds"] = float(combined)

    # 4. The band, with below and above reported separately.
    verdict = band_status(combined)
    if verdict == "below":
        base.update({"state": STATE_NO_SELECTION, "reason": REASON_ODDS_BELOW})
        return base
    if verdict == "above":
        base.update({"state": STATE_NO_SELECTION, "reason": REASON_ODDS_ABOVE})
        return base

    # The prices that produced this verdict stay here. They are not attached to
    # the legs: the public legs are MatchLab's selections, not a price feed.
    base.update({"state": STATE_AVAILABLE, "reason": REASON_QUALIFIED})
    return base


def build_payload(history_path, date, candidates=None, quotes_by_fixture=None,
                  candidates_error=None, threshold=THRESHOLD,
                  max_legs=MAX_LEGS, min_legs=1, verifier=None) -> dict:
    """Everything the Banker section needs for one day."""
    history = load_history(history_path)
    confirmed, withheld = partition_history(history.get("records", []),
                                            verifier=verifier)
    payload = {
        "date": date,
        "performance": _public_performance(performance(confirmed)),
        "history": [serialise_record(r) for r in
                    sorted(confirmed, key=lambda r: r["date"])],
        "quarantined_records": withheld,
    }

    record = published_for({"records": confirmed}, date)
    if record is not None:
        payload.update({"state": STATE_AVAILABLE,
                        "reason": REASON_PUBLISHED,
                        "today": serialise_record(record)})
        return _project(payload, PUBLIC_PAYLOAD_FIELDS)

    if candidates_error is not None:
        payload.update({"state": STATE_UNAVAILABLE,
                        "reason": REASON_FIXTURES_UNAVAILABLE,
                        "detail": str(candidates_error),
                        "today": None})
        return _project(payload, PUBLIC_PAYLOAD_FIELDS)

    payload.update(evaluate_today(
        candidates or [], quotes_by_fixture, threshold=threshold, verifier=verifier,
        max_legs=max_legs, min_legs=min_legs,
    ))
    payload["today"] = None
    return _project(payload, PUBLIC_PAYLOAD_FIELDS)
