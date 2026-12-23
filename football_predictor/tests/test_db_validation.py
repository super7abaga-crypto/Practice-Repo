"""Unit tests for input validation. No database needed."""

import math

import pytest

from db import validation


def test_clean_team_name_trims_and_rejects_blanks():
    assert validation.clean_team_name("  Arsenal FC  ") == "Arsenal FC"
    for bad in ("", "   ", None, 42, ["Arsenal"]):
        with pytest.raises(validation.ValidationError):
            validation.clean_team_name(bad)


def test_normalise_rating_accepts_numbers_and_numeric_strings():
    assert validation.normalise_rating(1500) == validation.Decimal("1500.0")
    assert validation.normalise_rating("1500.25") == validation.Decimal("1500.3")
    assert validation.normalise_rating(1609.6) == validation.Decimal("1609.6")


@pytest.mark.parametrize(
    "bad",
    [True, False, "not-a-number", None, float("nan"), float("inf"), -1, 4001, {"a": 1}],
)
def test_normalise_rating_rejects_bad_values(bad):
    with pytest.raises(validation.ValidationError):
        validation.normalise_rating(bad, "Arsenal FC")


def test_validate_ratings_requires_a_non_empty_mapping():
    with pytest.raises(validation.ValidationError):
        validation.validate_ratings({})
    with pytest.raises(validation.ValidationError):
        validation.validate_ratings([])


def test_validate_ratings_rejects_duplicates_after_trimming():
    with pytest.raises(validation.ValidationError, match="Duplicate team"):
        validation.validate_ratings({"Arsenal FC": 1500, " Arsenal FC ": 1501})


def test_validate_score_and_result_agrees_with_the_score():
    assert validation.validate_score_and_result(3, 0, "home_win") == (3, 0, "home_win")
    assert validation.validate_score_and_result(1, 1, "draw") == (1, 1, "draw")


@pytest.mark.parametrize(
    "home,away,result",
    [(3, 0, "draw"), (1, 1, "home_win"), (0, 2, "home_win"), (2, 2, "away_win")],
)
def test_validate_score_and_result_rejects_contradictions(home, away, result):
    with pytest.raises(validation.ValidationError, match="contradicts"):
        validation.validate_score_and_result(home, away, result)


@pytest.mark.parametrize("bad", [-1, 1.5, "3", None, 200])
def test_validate_goals_rejects_impossible_scores(bad):
    with pytest.raises(validation.ValidationError):
        validation.validate_goals(bad)


def test_validate_fixture_id_normalises_ints_and_rejects_junk():
    assert validation.validate_fixture_id(12345) == "12345"
    assert validation.validate_fixture_id("  abc ") == "abc"
    for bad in ("", "   ", None, True, 3.5):
        with pytest.raises(validation.ValidationError):
            validation.validate_fixture_id(bad)


def test_rating_bounds_are_inclusive():
    assert validation.normalise_rating(0) == 0
    assert validation.normalise_rating(4000) == validation.Decimal("4000.0")


def test_nan_is_never_accepted_as_a_rating():
    assert math.isnan(float("nan"))
    with pytest.raises(validation.ValidationError):
        validation.normalise_rating(float("nan"), "Arsenal FC")
