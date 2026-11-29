"""
Orchestration for Banker Of The Day.

Composes selection, odds validation and records into the single payload the
interface renders. Every outcome names the actual obstacle:

    available              - published record, or a qualified accumulator
    no_qualified_selection - rules ran; nothing eligible, or verified odds
                             outside 2.73-5.86 (below / above reported apart)
    unavailable            - required data missing: no fixtures, incomplete
                             predictions, or no provider-verified quotes

Ordering matters. Provider verification is checked BEFORE the band, so an
unauthenticated number never receives a band verdict. Missing odds are reported
as missing, never as a failed band check.
"""

import banker_verification
from banker_odds import (
    MAX_COMBINED,
    MIN_COMBINED,
    structural_problems,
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
    REASON_NO_ACCUMULATOR_IN_BAND,
    REASON_PROVISIONAL_CANDIDATES,
    REASON_SEARCH_INCOMPLETE,
    REASON_NO_FIXTURES,
    REASON_NO_VERIFIED_ODDS,
    REASON_ODDS_ABOVE,
    REASON_ODDS_BELOW,
    REASON_QUALIFIED,
    THRESHOLD,
    combined_model_probability,
    select_accumulator,
    select_legs,
)

STATE_AVAILABLE = "available"
STATE_NO_SELECTION = "no_qualified_selection"
STATE_UNAVAILABLE = "unavailable"

REASON_PUBLISHED = "published"
REASON_QUALIFIED = REASON_QUALIFIED
REASON_NO_FIXTURES = REASON_NO_FIXTURES
REASON_NO_ELIGIBLE = "no_eligible_selections"
REASON_FIXTURES_UNAVAILABLE = "fixtures_unavailable"
REASON_INCOMPLETE_PREDICTION = "incomplete_prediction"

#: Predictions the card may show when no accumulator qualifies. Enough to
#: explain the day, few enough to stay a card rather than a fixture list.
MAX_CANDIDATES = 3

#: The independence product is an analytical estimate, not a win probability.
INDEPENDENCE_LABEL = "unvalidated independence-based estimate"

#: ---------------------------------------------------------------- public shape
#: The public API is an allowlist, not a denylist. A field that is not named
#: below cannot be published, so a future edit cannot leak by forgetting to
#: strip something. Everything the interface needs is here; nothing else is.
PUBLIC_LEG_FIELDS = frozenset({
    "fixture_id", "home_team", "away_team", "competition",
    "kickoff_utc", "selection", "model_probability", "provisional",
})

PUBLIC_RECORD_FIELDS = frozenset({
    "date", "published_at", "status", "legs",
    "independence_estimate", "settlement_events",
})

#: A settlement event is stored, caller-supplied data that is later published,
#: so it gets its own schema rather than riding on the record's. Only a
#: timestamp and a mapping of known fixtures to permitted statuses may appear.
PUBLIC_SETTLEMENT_EVENT_FIELDS = frozenset({"at", "leg_statuses"})

PUBLIC_PERFORMANCE_FIELDS = frozenset({
    "total_published", "won", "lost", "void", "pending", "settled",
    "win_rate", "longest_win_streak", "longest_loss_streak",
})

PUBLIC_PAYLOAD_FIELDS = frozenset({
    "date", "state", "reason", "detail", "today",
    "history", "performance", "quarantined_records",
    "legs", "candidates", "evaluated", "eligible", "threshold", "max_legs",
    "independence_estimate", "competitions_checked", "competitions_failed",
    "search_complete",
})

#: Fields that may never appear in a public response, whatever any flag,
#: environment variable or later refactor says. Applied AFTER every other
#: decision, so no flag can reintroduce one.
RESTRICTED_FIELDS = frozenset({
    "quoted_odds", "quoted_at", "bookmaker", "bookmakers",
    "price", "prices", "decimal_odds", "odds",
    # A combined accumulator price, and any range over them, are price-derived
    # values whose publication is not approved. They are named here rather than
    # merely left out of an allowlist, so no later allowlist edit, environment
    # variable or flag can reintroduce them.
    "combined_odds", "odds_min", "odds_max",
    "signature", "signatures", "key_id",
    "provider", "provider_response", "attestation", "attestations",
    "raw", "source", "verification_method", "verified_at", "provider_verified",
})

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
    """The performance block, with the price range withheld unconditionally.

    `odds_min` and `odds_max` are combined accumulator prices in aggregate.
    Withholding each record's price while publishing its range would defeat the
    point of withholding, so neither is published at all.
    """
    return _project(perf, PUBLIC_PERFORMANCE_FIELDS)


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
    combined price is never included in the public record: publishing it needs
    written provider clarification and a separate CEO approval, so no switch or
    setting can turn it on. The result is projected through the allowlist
    afterwards so a mistake here cannot leak.
    """
    view = {
        "date": record["date"],
        "published_at": record.get("published_at"),
        "status": settlement_status(record),
        "legs": [_project(leg, PUBLIC_LEG_FIELDS) for leg in record["legs"]],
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
            "provisional": leg.provisional,
        }
        for leg in legs
    ]


def evaluate_today(candidates, quotes_by_fixture=None, threshold=THRESHOLD,
                   max_legs=MAX_LEGS, min_legs=1, verifier=None) -> dict:
    """Run the rules and the odds gate for one day.

    `quotes_by_fixture` maps fixture_id -> banker_odds.Quote. No provider client
    exists, so in production it is empty and a model-qualified accumulator
    reports as awaiting verified odds rather than being dressed up as
    publishable.

    The accumulator is searched, not assumed: every subset of the day's
    qualifying predictions, up to `max_legs`, is priced from genuine quoted
    decimals, and the strongest subset inside the band wins. Fewer legs are
    preferred, so a leg is never added merely to reach a price.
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
        "candidates": [],
        "combined_odds": None,
        "independence_estimate": None,
        "search_complete": True,
    }

    if not result.qualified:
        # An empty calendar is a determinable answer ("nothing on"), not missing
        # data, so it is a no-selection day rather than an unavailable one. The
        # strongest predictions ride along so the card can explain itself.
        shown = result.predictions[:MAX_CANDIDATES]
        reason = result.reason
        # When every prediction on offer rests on a default rating, the honest
        # obstacle is the missing rating, not the probability threshold.
        if shown and all(leg.provisional for leg in shown):
            reason = REASON_PROVISIONAL_CANDIDATES
        base.update({
            "state": STATE_NO_SELECTION,
            "reason": reason,
            "candidates": _legs_payload(shown),
        })
        return base

    # Only a verified quote may price a leg. Structure is checked first, then
    # authenticity against the registry; a leg that fails either is excluded
    # rather than priced from the model.
    verify = verifier or banker_verification.is_verified
    prices = {}
    for leg in result.ranked:
        quote = quotes_by_fixture.get(leg.fixture_id)
        if quote is None or structural_problems(quote):
            continue
        if not verify(leg.fixture_id, leg.selection, quote.bookmaker,
                      quote.decimal_odds, quote.quoted_at):
            continue
        prices[leg.fixture_id] = quote.decimal_odds

    chosen, reason, complete = select_accumulator(
        result.ranked, prices, MIN_COMBINED, MAX_COMBINED,
        max_legs=max_legs, min_legs=min_legs,
    )
    base["search_complete"] = complete

    if not chosen:
        # A qualifier with no usable price is the binding constraint: the band
        # verdict could change once its price arrives, so it is reported as
        # missing odds rather than as a failed band check.
        missing_odds = len(result.ranked) > len(prices)
        # An incomplete search must never be dressed as a band verdict.
        if reason == REASON_SEARCH_INCOMPLETE:
            effective = REASON_SEARCH_INCOMPLETE
        else:
            effective = (REASON_NO_VERIFIED_ODDS
                         if reason == REASON_NO_VERIFIED_ODDS or missing_odds
                         else reason)
        base.update({
            "state": (STATE_UNAVAILABLE if effective == REASON_NO_VERIFIED_ODDS
                      else STATE_NO_SELECTION),
            "reason": effective,
            "candidates": _legs_payload(result.predictions[:MAX_CANDIDATES]),
        })
        if effective == REASON_NO_VERIFIED_ODDS:
            base["detail"] = ("no verified bookmaker price for at least one "
                              "qualifying selection")
        return base

    base["legs"] = _legs_payload(chosen)
    base["independence_estimate"] = independence_estimate(chosen)
    # The combined price was computed inside the search, for the band verdict
    # only. It is never attached to a public field: publishing it needs written
    # provider clarification and a separate CEO approval.
    base.update({"state": STATE_AVAILABLE, "reason": REASON_QUALIFIED})
    return base


def build_payload(history_path, date, candidates=None, quotes_by_fixture=None,
                  candidates_error=None, threshold=THRESHOLD,
                  max_legs=MAX_LEGS, min_legs=1, verifier=None,
                  competitions_checked=None, competitions_failed=None) -> dict:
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
        "competitions_checked": competitions_checked,
        "competitions_failed": competitions_failed,
    }

    record = published_for({"records": confirmed}, date)
    if record is not None:
        payload.update({"state": STATE_AVAILABLE,
                        "reason": REASON_PUBLISHED,
                        "today": serialise_record(record)})
        return _project(payload, PUBLIC_PAYLOAD_FIELDS)

    if candidates_error is not None:
        # The upstream failed for every competition we asked about. That is a
        # provider problem, not an empty calendar, and it must never be
        # reported as "no fixtures".
        payload.update({"state": STATE_UNAVAILABLE,
                        "reason": REASON_FIXTURES_UNAVAILABLE,
                        "detail": str(candidates_error),
                        "candidates": [],
                        "today": None})
        return _project(payload, PUBLIC_PAYLOAD_FIELDS)

    payload.update(evaluate_today(
        candidates or [], quotes_by_fixture, threshold=threshold, verifier=verifier,
        max_legs=max_legs, min_legs=min_legs,
    ))
    payload["today"] = None
    return _project(payload, PUBLIC_PAYLOAD_FIELDS)
