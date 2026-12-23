"""db.validation — one place that decides what a valid rating or fixture is.

Everything that reaches the database passes through here first, so an import
file, a CLI argument and a future scheduled job are all held to the same rules.
Rejecting bad input loudly is the point: a silently coerced rating is a wrong
prediction later.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

RATING_MIN = Decimal("0")
RATING_MAX = Decimal("4000")
RESULT_VALUES = ("home_win", "draw", "away_win")


class ValidationError(ValueError):
    """Input that must not be stored."""


def clean_team_name(name: object) -> str:
    if not isinstance(name, str):
        raise ValidationError(f"Team name must be a string, got {type(name).__name__}")
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("Team name must not be blank")
    if len(cleaned) > 120:
        raise ValidationError(f"Team name is too long ({len(cleaned)} characters)")
    return cleaned


def normalise_rating(value: object, team: str = "") -> Decimal:
    """Return a NUMERIC(7,1)-safe Decimal, or raise ValidationError."""
    label = f" for {team}" if team else ""
    if isinstance(value, bool):  # bool is an int subclass; reject it explicitly
        raise ValidationError(f"Rating{label} must be a number, got a boolean")
    if isinstance(value, str):
        try:
            value = Decimal(value.strip())
        except (InvalidOperation, AttributeError) as exc:
            raise ValidationError(f"Rating{label} is not a number: {value!r}") from exc
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise ValidationError(f"Rating{label} must be finite, got {value!r}")

    try:
        rating = Decimal(str(value)) if not isinstance(value, Decimal) else value
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"Rating{label} is not a number: {value!r}") from exc

    if rating.is_nan() or rating.is_infinite():
        raise ValidationError(f"Rating{label} must be finite, got {value!r}")
    if rating < RATING_MIN or rating > RATING_MAX:
        raise ValidationError(
            f"Rating{label} must be between {RATING_MIN} and {RATING_MAX}, got {rating}"
        )
    return rating.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def validate_ratings(mapping: object) -> dict[str, Decimal]:
    """Validate a whole {team: rating} mapping, returning cleaned Decimals."""
    if not isinstance(mapping, dict):
        raise ValidationError(f"Ratings must be a mapping, got {type(mapping).__name__}")
    if not mapping:
        raise ValidationError("Ratings mapping is empty")

    cleaned: dict[str, Decimal] = {}
    for raw_team, raw_rating in mapping.items():
        team = clean_team_name(raw_team)
        if team in cleaned:
            raise ValidationError(f"Duplicate team after trimming: {team!r}")
        cleaned[team] = normalise_rating(raw_rating, team)
    return cleaned


def validate_result(result: object) -> str:
    if result not in RESULT_VALUES:
        raise ValidationError(
            f"Result must be one of {list(RESULT_VALUES)}, got {result!r}"
        )
    return str(result)


def validate_goals(value: object, label: str = "goals") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{label} must be an integer, got {value!r}")
    if value < 0:
        raise ValidationError(f"{label} must not be negative, got {value}")
    if value > 99:
        raise ValidationError(f"{label} looks implausible: {value}")
    return value


def validate_score_and_result(home_goals: object, away_goals: object, result: object) -> tuple[int, int, str]:
    """Check that the score and the result agree. Mismatches are rejected."""
    home = validate_goals(home_goals, "home_goals")
    away = validate_goals(away_goals, "away_goals")
    outcome = validate_result(result)

    expected = "home_win" if home > away else "away_win" if away > home else "draw"
    if outcome != expected:
        raise ValidationError(
            f"Result {outcome!r} contradicts the score {home}-{away} (expected {expected!r})"
        )
    return home, away, outcome


def validate_fixture_id(value: object) -> str:
    if isinstance(value, bool):
        raise ValidationError("Fixture id must be a string or integer, got a boolean")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Fixture id must be a non-empty string, got {value!r}")
    cleaned = value.strip()
    if len(cleaned) > 64:
        raise ValidationError(f"Fixture id is too long ({len(cleaned)} characters)")
    return cleaned
