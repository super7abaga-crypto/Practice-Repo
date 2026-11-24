"""
Leakage guards for the walk-forward evaluation.

These are the tests that matter most: a beautiful log-loss is worthless if a
fixture was scored using knowledge of its own result.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tools"))

import evaluate_walk_forward as ev  # noqa: E402


def _rows(final_result="home_win"):
    """Six chronological PL matches in the 2025/26 season."""
    fixtures = [
        ("2025-09-01T14:00:00Z", "Alpha FC", "Beta FC", "home_win"),
        ("2025-09-08T14:00:00Z", "Gamma FC", "Alpha FC", "away_win"),
        ("2025-09-15T14:00:00Z", "Beta FC", "Gamma FC", "draw"),
        ("2025-09-22T14:00:00Z", "Alpha FC", "Gamma FC", "home_win"),
        ("2025-09-29T14:00:00Z", "Gamma FC", "Beta FC", "away_win"),
        ("2025-10-06T14:00:00Z", "Beta FC", "Alpha FC", final_result),
    ]
    return [{"utc": u, "comp": "PL", "home": h, "away": a, "result": r}
            for u, h, a, r in fixtures]


def test_predictions_are_recorded_before_the_result_is_applied():
    records, _ = ev.walk_forward(_rows(), warmup_year=2025, eval_years=(2025,))
    assert len(records) == 6
    # The first fixture must be predicted from the default: nothing precedes it.
    first = records[0]
    assert first["probs"]["home_win"] == pytest.approx(0.407, abs=0.001)


def test_a_fixtures_own_result_cannot_change_its_prediction():
    """Flip the last result; every earlier prediction must be untouched."""
    a, _ = ev.walk_forward(_rows("home_win"), warmup_year=2025, eval_years=(2025,))
    b, _ = ev.walk_forward(_rows("away_win"), warmup_year=2025, eval_years=(2025,))
    for earlier_a, earlier_b in zip(a[:-1], b[:-1]):
        assert earlier_a["probs"] == earlier_b["probs"], "a later result leaked backwards"


def test_a_fixture_never_sees_its_own_result():
    """Flipping the final result cannot change the final prediction."""
    a, _ = ev.walk_forward(_rows("home_win"), warmup_year=2025, eval_years=(2025,))
    b, _ = ev.walk_forward(_rows("away_win"), warmup_year=2025, eval_years=(2025,))
    assert a[-1]["probs"] == b[-1]["probs"]


def test_later_results_do_not_reach_earlier_predictions():
    """Flip a MIDDLE result: earlier predictions hold, later ones move."""
    rows_a = _rows()
    rows_b = _rows()
    rows_b[2]["result"] = "away_win"          # 3rd fixture flipped
    a, _ = ev.walk_forward(rows_a, warmup_year=2025, eval_years=(2025,))
    b, _ = ev.walk_forward(rows_b, warmup_year=2025, eval_years=(2025,))
    for i in range(3):                        # nothing before it may move
        assert a[i]["probs"] == b[i]["probs"], f"prediction {i} was contaminated"
    assert any(a[i]["probs"] != b[i]["probs"] for i in range(3, 6)), \
        "the changed result had no effect at all, so the test proves nothing"


def test_every_prediction_is_reproducible_from_pre_kickoff_data():
    rows = _rows()
    records, _ = ev.walk_forward(rows, warmup_year=2025, eval_years=(2025,))
    checked = ev.verify_no_leakage(rows, records, warmup_year=2025, sample=6)
    assert checked == 6


def test_season_boundary_is_july_to_june():
    assert ev.season_of("2025-08-01T00:00:00Z") == 2025
    assert ev.season_of("2025-12-31T00:00:00Z") == 2025
    assert ev.season_of("2026-01-01T00:00:00Z") == 2025
    assert ev.season_of("2026-07-31T00:00:00Z") == 2025
    assert ev.season_of("2026-08-01T00:00:00Z") == 2026


def test_base_rate_uses_only_the_pre_evaluation_period():
    rows = _rows()
    # Everything here is 2025/26, so evaluating that season leaves no prior.
    with pytest.raises(ValueError):
        ev.base_rate_reference(rows, eval_years=(2025,))
    # Evaluating the NEXT season uses the 2025/26 rows as the prior.
    _, probs, total = ev.base_rate_reference(rows, eval_years=(2026,))
    assert total == 6
    assert sum(probs.values()) == pytest.approx(1.0)
    assert probs["home_win"] == pytest.approx(3 / 6)
