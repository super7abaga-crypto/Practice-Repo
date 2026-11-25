"""
Selection rules for Banker Of The Day.

This module consumes 1X2 probabilities that the existing engine already
produced. It never calls the engine, never recomputes a probability and never
converts a probability into a price - odds live in banker_odds.py and arrive
only as verified bookmaker quotes.

Rules, as agreed:
  * 1X2 only (home_win, draw, away_win).
  * Every selection must carry a model probability of at least 0.70.
  * At most three selections.
  * No forcing: too few candidates means "No qualified Banker today".
"""

import math
from dataclasses import dataclass, field

THRESHOLD = 0.70
MAX_LEGS = 3
MARKETS = ("home_win", "draw", "away_win")
SUM_TOLERANCE = 0.02

# Reason codes name the ACTUAL obstacle. "No fixtures to look at" and "fixtures
# looked at, none good enough" are different outcomes and must not be merged.
REASON_QUALIFIED = "qualified"
REASON_NO_FIXTURES = "no_fixtures"
REASON_NO_ELIGIBLE_SELECTIONS = "no_eligible_selections"


class IncompletePrediction(ValueError):
    """A candidate is missing or carries unusable 1X2 probabilities."""


@dataclass(frozen=True)
class Candidate:
    fixture_id: str
    home_team: str
    away_team: str
    competition: str
    kickoff_utc: str
    probabilities: dict


@dataclass(frozen=True)
class Leg:
    fixture_id: str
    home_team: str
    away_team: str
    competition: str
    kickoff_utc: str
    selection: str
    model_probability: float


@dataclass
class SelectionResult:
    legs: list = field(default_factory=list)
    reason: str = REASON_NO_FIXTURES
    evaluated: int = 0
    eligible: int = 0
    dropped_duplicates: int = 0

    @property
    def qualified(self) -> bool:
        return self.reason == REASON_QUALIFIED


def _validated(probabilities) -> dict:
    """Return a clean 1X2 dict, or raise IncompletePrediction."""
    if not isinstance(probabilities, dict):
        raise IncompletePrediction("probabilities must be a mapping")
    cleaned = {}
    for market in MARKETS:
        if market not in probabilities:
            raise IncompletePrediction(f"missing probability for {market}")
        value = probabilities[market]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise IncompletePrediction(f"{market} probability is not numeric")
        if not math.isfinite(value):
            raise IncompletePrediction(f"{market} probability is not finite")
        if value < 0 or value > 1:
            raise IncompletePrediction(f"{market} probability outside 0..1")
        cleaned[market] = float(value)
    total = sum(cleaned.values())
    if abs(total - 1.0) > SUM_TOLERANCE:
        raise IncompletePrediction(
            f"probabilities sum to {total:.3f}, expected about 1.0"
        )
    return cleaned


def best_outcome(probabilities) -> tuple:
    """Highest-probability 1X2 outcome and its model probability."""
    cleaned = _validated(probabilities)
    selection = max(MARKETS, key=lambda m: cleaned[m])
    return selection, cleaned[selection]


def select_legs(candidates, threshold=THRESHOLD, max_legs=MAX_LEGS,
                min_legs=1) -> SelectionResult:
    """Apply the rules and return at most `max_legs` legs.

    Duplicate fixtures are collapsed before ranking, so the same match can
    never appear twice in one accumulator.
    """
    result = SelectionResult()
    seen = set()
    unique = []
    for candidate in candidates or []:
        fixture_id = getattr(candidate, "fixture_id", None)
        if not fixture_id:
            raise IncompletePrediction("candidate has no fixture_id")
        if fixture_id in seen:
            result.dropped_duplicates += 1
            continue
        seen.add(fixture_id)
        unique.append(candidate)

    result.evaluated = len(unique)
    if not unique:
        result.reason = REASON_NO_FIXTURES
        return result

    ranked = []
    for candidate in unique:
        selection, probability = best_outcome(candidate.probabilities)
        if probability >= threshold:
            ranked.append(
                Leg(
                    fixture_id=candidate.fixture_id,
                    home_team=candidate.home_team,
                    away_team=candidate.away_team,
                    competition=candidate.competition,
                    kickoff_utc=candidate.kickoff_utc,
                    selection=selection,
                    model_probability=round(probability, 4),
                )
            )

    result.eligible = len(ranked)
    if not ranked:
        result.reason = REASON_NO_ELIGIBLE_SELECTIONS
        return result

    ranked.sort(key=lambda leg: (-leg.model_probability, leg.kickoff_utc,
                                 leg.fixture_id))
    chosen = ranked[:max_legs]
    if len(chosen) < max(1, min_legs):
        result.reason = REASON_NO_ELIGIBLE_SELECTIONS
        return result

    result.legs = chosen
    result.reason = REASON_QUALIFIED
    return result


def combined_model_probability(legs) -> float:
    """Product of the leg probabilities.

    This assumes the legs are independent. That is an approximation, not a
    verified property, so the value is always surfaced as a model-implied
    estimate and never as a chance of winning or as a price.
    """
    if not legs:
        raise IncompletePrediction("no legs to combine")
    total = 1.0
    for leg in legs:
        total *= leg.model_probability
    return round(total, 6)
