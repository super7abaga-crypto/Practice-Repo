"""
Orchestration for Banker Of The Day.

Composes selection, odds validation and records into the single payload the
interface renders. The state machine is deliberately conservative:

    available              - a published record exists, with verified quotes
    no_qualified_selection - rules evaluated and nothing qualified
    unavailable            - required data is missing, so nothing can be judged

A model-qualified accumulator with no verified bookmaker quotes is
"unavailable", never "available". Missing odds must not silently become 1.00,
an estimate or a model-derived price.
"""

from banker_odds import OddsUnavailable, combined_odds, in_band
from banker_records import load_history, performance, settlement_status
from banker_selection import (
    MAX_LEGS,
    REASON_QUALIFIED,
    THRESHOLD,
    combined_model_probability,
    select_legs,
)

STATE_AVAILABLE = "available"
STATE_NO_SELECTION = "no_qualified_selection"
STATE_UNAVAILABLE = "unavailable"

REASON_NO_ODDS = "no_verified_odds_source"
REASON_ODDS_OUT_OF_BAND = "odds_out_of_band"


def published_for(history, date):
    """The frozen publication for a date, if one exists."""
    for record in history.get("records", []):
        if record.get("date") == date:
            return record
    return None


def serialise_record(record) -> dict:
    """Shape a stored record for the interface, with derived status."""
    return {
        "date": record["date"],
        "published_at": record.get("published_at"),
        "status": settlement_status(record),
        "legs": [
            {
                "fixture_id": leg["fixture_id"],
                "home_team": leg["home_team"],
                "away_team": leg["away_team"],
                "competition": leg["competition"],
                "kickoff_utc": leg["kickoff_utc"],
                "selection": leg["selection"],
                "model_probability": leg["model_probability"],
                "quoted_odds": leg["quoted_odds"],
                "bookmaker": leg["bookmaker"],
                "quoted_at": leg["quoted_at"],
            }
            for leg in record["legs"]
        ],
        "combined_odds": record["combined_odds"],
        "combined_model_probability": record["combined_model_probability"],
        "independence_assumption": True,
        "odds_verified": record.get("odds_verified", False),
        "settlement_events": record.get("settlement_events", []),
    }


def evaluate_today(candidates, quotes_by_fixture=None, threshold=THRESHOLD,
                   max_legs=MAX_LEGS, min_legs=1) -> dict:
    """Run the rules and the odds gate for one day.

    `quotes_by_fixture` maps fixture_id -> banker_odds.Quote. In Phase C1 no
    provider exists, so it is empty and a model-qualified accumulator reports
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
    }

    if not result.qualified:
        base.update({
            "state": STATE_NO_SELECTION,
            "reason": result.reason,
            "legs": [],
            "combined_odds": None,
        })
        return base

    legs = [
        {
            "fixture_id": leg.fixture_id,
            "home_team": leg.home_team,
            "away_team": leg.away_team,
            "competition": leg.competition,
            "kickoff_utc": leg.kickoff_utc,
            "selection": leg.selection,
            "model_probability": leg.model_probability,
        }
        for leg in result.legs
    ]

    quotes = [quotes_by_fixture.get(leg.fixture_id) for leg in result.legs]
    if any(quote is None for quote in quotes):
        base.update({
            "state": STATE_UNAVAILABLE,
            "reason": REASON_NO_ODDS,
            "legs": legs,
            "combined_odds": None,
            "combined_model_probability": combined_model_probability(result.legs),
        })
        return base

    try:
        combined = combined_odds(quotes)
    except OddsUnavailable as exc:
        base.update({
            "state": STATE_UNAVAILABLE,
            "reason": REASON_NO_ODDS,
            "detail": str(exc),
            "legs": legs,
            "combined_odds": None,
        })
        return base

    if not in_band(combined):
        base.update({
            "state": STATE_NO_SELECTION,
            "reason": REASON_ODDS_OUT_OF_BAND,
            "legs": legs,
            "combined_odds": float(combined),
            "combined_model_probability": combined_model_probability(result.legs),
        })
        return base

    base.update({
        "state": STATE_AVAILABLE,
        "reason": REASON_QUALIFIED,
        "legs": [
            dict(leg, quoted_odds=float(quote.decimal_odds),
                 bookmaker=quote.bookmaker, quoted_at=quote.quoted_at)
            for leg, quote in zip(legs, quotes)
        ],
        "combined_odds": float(combined),
        "combined_model_probability": combined_model_probability(result.legs),
        "independence_assumption": True,
    })
    return base


def build_payload(history_path, date, candidates=None, quotes_by_fixture=None,
                  candidates_error=None, threshold=THRESHOLD,
                  max_legs=MAX_LEGS, min_legs=1) -> dict:
    """Everything the Banker section needs for one day."""
    history = load_history(history_path)
    payload = {
        "date": date,
        "performance": performance(history.get("records", [])),
        "history": [serialise_record(r) for r in
                    sorted(history.get("records", []), key=lambda r: r["date"])],
    }

    record = published_for(history, date)
    if record is not None:
        payload.update({"state": STATE_AVAILABLE,
                        "reason": "published",
                        "today": serialise_record(record)})
        return payload

    if candidates_error is not None:
        payload.update({"state": STATE_UNAVAILABLE,
                        "reason": "fixtures_unavailable",
                        "detail": str(candidates_error),
                        "today": None})
        return payload

    payload.update(evaluate_today(
        candidates or [], quotes_by_fixture, threshold=threshold,
        max_legs=max_legs, min_legs=min_legs,
    ))
    payload["today"] = None
    return payload
