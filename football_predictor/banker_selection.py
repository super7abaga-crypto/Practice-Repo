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
from itertools import combinations

from banker_odds import OddsUnavailable, combine_prices

THRESHOLD = 0.70
MAX_LEGS = 3

#: Safety valve on the exhaustive search. A realistic day across six
#: competitions yields a few dozen qualifying legs at most, and the largest
#: measured case (sixty legs) is about 36,000 combinations, so this bound is not
#: reached in practice. It exists only so a pathological input cannot stall a
#: request, and reaching it is reported as an incomplete search rather than as
#: a band failure.
MAX_SEARCH_COMBINATIONS = 250_000
MARKETS = ("home_win", "draw", "away_win")
SUM_TOLERANCE = 0.02

# Reason codes name the ACTUAL obstacle. "No fixtures to look at" and "fixtures
# looked at, none good enough" are different outcomes and must not be merged.
REASON_QUALIFIED = "qualified"
REASON_NO_FIXTURES = "no_fixtures"
REASON_NO_ELIGIBLE_SELECTIONS = "no_eligible_selections"
REASON_NO_VERIFIED_ODDS = "no_verified_odds"
REASON_ODDS_BELOW = "odds_below_minimum"
REASON_ODDS_ABOVE = "odds_above_maximum"
#: Some prices sit below the band and others above it, so no single subset of
#: the day's qualifiers lands inside. Distinct from a one-sided miss.
REASON_NO_ACCUMULATOR_IN_BAND = "no_accumulator_in_band"
#: The combination search hit its safety bound, so "nothing qualified" would be
#: a claim the search did not actually establish.
REASON_SEARCH_INCOMPLETE = "search_incomplete"
#: Predictions exist but every one of them rests on a default rating, because
#: neither club in the fixture is rated. Distinct from missing odds.
REASON_PROVISIONAL_CANDIDATES = "provisional_candidates"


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
    #: False when the club has no rating and the default 1500 was used. A
    #: prediction built from two fallbacks is provisional, not measured.
    home_rated: bool = True
    away_rated: bool = True


@dataclass(frozen=True)
class Leg:
    fixture_id: str
    home_team: str
    away_team: str
    competition: str
    kickoff_utc: str
    selection: str
    model_probability: float
    #: True when either side fell back to the default rating.
    provisional: bool = False


@dataclass
class SelectionResult:
    legs: list = field(default_factory=list)
    reason: str = REASON_NO_FIXTURES
    evaluated: int = 0
    eligible: int = 0
    dropped_duplicates: int = 0
    #: Every candidate's strongest 1X2 outcome, ranked, threshold or not. This
    #: is what the interface shows on a day with no qualified accumulator, so a
    #: blank card is never mistaken for a broken one.
    predictions: list = field(default_factory=list)
    #: The same list restricted to legs that clear the probability threshold.
    ranked: list = field(default_factory=list)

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

    predictions = []
    for candidate in unique:
        selection, probability = best_outcome(candidate.probabilities)
        predictions.append(
            Leg(
                fixture_id=candidate.fixture_id,
                home_team=candidate.home_team,
                away_team=candidate.away_team,
                competition=candidate.competition,
                kickoff_utc=candidate.kickoff_utc,
                selection=selection,
                model_probability=round(probability, 4),
                provisional=not (candidate.home_rated and candidate.away_rated),
            )
        )

    # Strongest first, then a stable, deterministic tie-break so the same
    # fixtures always produce the same card.
    predictions.sort(key=lambda leg: (-leg.model_probability, leg.kickoff_utc,
                                      leg.fixture_id))
    result.predictions = predictions

    ranked = [leg for leg in predictions if leg.model_probability >= threshold]
    result.ranked = ranked
    result.eligible = len(ranked)
    if not ranked:
        result.reason = REASON_NO_ELIGIBLE_SELECTIONS
        return result

    chosen = ranked[:max_legs]
    if len(chosen) < max(1, min_legs):
        result.reason = REASON_NO_ELIGIBLE_SELECTIONS
        return result

    result.legs = chosen
    result.reason = REASON_QUALIFIED
    return result


def select_accumulator(legs, prices, min_odds, max_odds, max_legs=MAX_LEGS,
                       min_legs=1, combination_cap=MAX_SEARCH_COMBINATIONS):
    """The strongest subset of `legs` whose real prices land inside the band.

    `prices` maps fixture_id to a genuine quoted decimal. A leg with no price
    cannot take part: missing odds are reported as missing, never priced from
    the model.

    Preference, as directed by the CEO:
      1. Fewest legs that satisfy the band, so no leg is added to reach a price.
      2. Among those, the highest product of model probabilities.
      3. A deterministic tie-break, so a rerun produces the same card.

    Every size is searched exhaustively across every priced qualifier. An
    earlier version bounded the pair and triple search with a ranking cut, which
    could discard a valid combination and then report the band as the reason.
    The cap that remains is a safety valve for pathological input only, and when
    it is reached the search says so instead of claiming nothing qualified.

    Returns (legs, reason, complete).
    """
    priced = [leg for leg in legs if prices.get(leg.fixture_id) is not None]
    if not priced:
        return [], REASON_NO_VERIFIED_ODDS, True

    # Canonical order, so the answer cannot depend on how the caller sorted the
    # day. Both the search order and the tie-break follow from it.
    priced.sort(key=lambda leg: (-leg.model_probability, leg.fixture_id))

    floor = max(1, min_legs)
    ceiling = max(1, max_legs)
    sizes = [size for size in range(floor, ceiling + 1) if size <= len(priced)]

    # What the day can actually reach, over every priced leg.
    ordered = sorted(prices[leg.fixture_id] for leg in priced)
    lowest = combine_prices(ordered[:min(floor, len(ordered))])
    largest = combine_prices(ordered[::-1][:min(ceiling, len(ordered))])

    complete = True
    if _combination_count(len(priced), sizes) > combination_cap:
        # Deterministic truncation by the canonical order, and the result is
        # flagged so no band verdict can be presented as a complete search.
        complete = False
        keep = len(priced)
        while keep > floor and _combination_count(keep, sizes) > combination_cap:
            keep -= 1
        priced = priced[:max(keep, floor)]
        sizes = [size for size in range(floor, ceiling + 1) if size <= len(priced)]

    for size in sizes:
        best = None
        for combo in combinations(priced, size):
            try:
                product = combine_prices([prices[leg.fixture_id] for leg in combo])
            except OddsUnavailable:
                continue
            if product < min_odds or product > max_odds:
                continue
            strength = 1.0
            for leg in combo:
                strength *= leg.model_probability
            key = (-round(strength, 9), tuple(leg.fixture_id for leg in combo))
            if best is None or key < best[0]:
                best = (key, list(combo))
        if best is not None:
            return best[1], REASON_QUALIFIED, complete

    if not complete:
        return [], REASON_SEARCH_INCOMPLETE, False
    if largest < min_odds:
        return [], REASON_ODDS_BELOW, True
    if lowest > max_odds:
        return [], REASON_ODDS_ABOVE, True
    return [], REASON_NO_ACCUMULATOR_IN_BAND, True


def _combination_count(legs_count, sizes):
    """How many combinations the requested sizes would enumerate."""
    return sum(math.comb(legs_count, size) for size in sizes)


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
