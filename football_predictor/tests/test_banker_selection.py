"""
Selection rules for Banker Of The Day.

The module consumes 1X2 probabilities produced elsewhere; these tests supply
them directly so the rules can be exercised without the engine.
"""

import pytest

import banker_selection as sel


def candidate(fixture_id, home_p, draw_p, away_p, kickoff="2026-11-25T15:00:00Z"):
    return sel.Candidate(
        fixture_id=str(fixture_id),
        home_team=f"Home {fixture_id}",
        away_team=f"Away {fixture_id}",
        competition="PL",
        kickoff_utc=kickoff,
        probabilities={"home_win": home_p, "draw": draw_p, "away_win": away_p},
    )


def test_one_valid_selection_is_a_valid_accumulator():
    result = sel.select_legs([candidate(1, 0.80, 0.12, 0.08)])
    assert result.qualified
    assert len(result.legs) == 1
    assert result.legs[0].selection == "home_win"


def test_two_selection_accumulator():
    result = sel.select_legs([candidate(1, 0.80, 0.12, 0.08), candidate(2, 0.10, 0.20, 0.70)])
    assert result.qualified
    assert len(result.legs) == 2
    assert {leg.selection for leg in result.legs} == {"home_win", "away_win"}


def test_three_selection_accumulator_is_capped_at_three():
    many = [candidate(i, 0.85, 0.10, 0.05) for i in range(1, 7)]
    result = sel.select_legs(many)
    assert result.qualified
    assert len(result.legs) == sel.MAX_LEGS == 3
    assert result.eligible == 6


def test_fewer_than_three_eligible_still_selects_what_qualifies():
    result = sel.select_legs([candidate(1, 0.90, 0.06, 0.04), candidate(2, 0.40, 0.30, 0.30)])
    assert result.qualified
    assert len(result.legs) == 1
    assert result.eligible == 1


def test_min_legs_can_reject_a_thin_day():
    result = sel.select_legs([candidate(1, 0.90, 0.06, 0.04)], min_legs=2)
    assert not result.qualified
    assert result.reason == sel.REASON_NO_ELIGIBLE_SELECTIONS


def test_no_eligible_selection():
    result = sel.select_legs([candidate(1, 0.45, 0.30, 0.25)])
    assert not result.qualified
    assert result.reason == sel.REASON_NO_ELIGIBLE_SELECTIONS
    assert result.legs == []


def test_no_candidates_at_all():
    assert sel.select_legs([]).reason == sel.REASON_NO_FIXTURES
    assert sel.select_legs(None).reason == sel.REASON_NO_FIXTURES


def test_threshold_is_inclusive_at_seventy_percent():
    at = sel.select_legs([candidate(1, 0.70, 0.20, 0.10)])
    below = sel.select_legs([candidate(2, 0.699, 0.201, 0.10)])
    assert at.qualified
    assert not below.qualified


def test_selections_ranked_by_probability():
    result = sel.select_legs([
        candidate(1, 0.72, 0.18, 0.10),
        candidate(2, 0.88, 0.07, 0.05),
        candidate(3, 0.79, 0.13, 0.08),
    ])
    assert [leg.model_probability for leg in result.legs] == [0.88, 0.79, 0.72]


def test_duplicate_fixture_is_collapsed():
    duplicate = candidate(7, 0.90, 0.06, 0.04)
    result = sel.select_legs([duplicate, duplicate, candidate(8, 0.80, 0.12, 0.08)])
    assert result.dropped_duplicates == 1
    assert len(result.legs) == 2
    assert len({leg.fixture_id for leg in result.legs}) == 2


def test_duplicate_cannot_inflate_an_accumulator_to_three_legs():
    one = candidate(9, 0.95, 0.03, 0.02)
    result = sel.select_legs([one, one, one])
    assert len(result.legs) == 1


@pytest.mark.parametrize("probs", [
    {},
    {"home_win": 0.8, "draw": 0.2},
    {"home_win": 0.8, "draw": 0.2, "away_win": None},
    {"home_win": 0.8, "draw": 0.2, "away_win": "0.0"},
    {"home_win": 0.8, "draw": 0.2, "away_win": float("nan")},
    {"home_win": 1.4, "draw": -0.2, "away_win": -0.2},
    {"home_win": 0.5, "draw": 0.1, "away_win": 0.1},
])
def test_incomplete_or_invalid_predictions_are_rejected(probs):
    with pytest.raises(sel.IncompletePrediction):
        sel.best_outcome(probs)


def test_candidate_without_fixture_id_is_rejected():
    bad = sel.Candidate("", "A", "B", "PL", "t", {"home_win": 0.8, "draw": 0.1, "away_win": 0.1})
    with pytest.raises(sel.IncompletePrediction):
        sel.select_legs([bad])


def test_combined_model_probability_is_the_product():
    legs = sel.select_legs([
        candidate(1, 0.80, 0.12, 0.08),
        candidate(2, 0.75, 0.15, 0.10),
    ]).legs
    assert sel.combined_model_probability(legs) == pytest.approx(0.60)


def test_combined_model_probability_requires_legs():
    with pytest.raises(sel.IncompletePrediction):
        sel.combined_model_probability([])


def test_selection_is_deterministic_for_equal_probabilities():
    first = sel.select_legs([candidate(3, 0.80, 0.12, 0.08), candidate(1, 0.80, 0.12, 0.08)])
    second = sel.select_legs([candidate(1, 0.80, 0.12, 0.08), candidate(3, 0.80, 0.12, 0.08)])
    assert [leg.fixture_id for leg in first.legs] == [leg.fixture_id for leg in second.legs]
