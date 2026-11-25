"""
Odds validation for Banker Of The Day.

All prices here are SYNTHETIC TEST FIXTURES. They are deliberately constructed
numbers used to exercise the validator; none of them is a bookmaker quote and
none may reach the interface.
"""

import pytest
from decimal import Decimal

import banker_odds as odds

BOOK = "Synthetic Test Book (not a real bookmaker)"
STAMP = "2026-11-25T09:00:00Z"


def synthetic_quote(price, source="bookmaker"):
    """TEST ONLY. A fabricated price for validator tests.

    source="synthetic" models how a test value would look if it ever tried to
    reach production: it must be refused.
    """
    return odds.parse_quote(price, BOOK, STAMP, source=source)


def test_single_quote_is_its_own_combined_price():
    assert odds.combined_odds([synthetic_quote("2.50")]) == Decimal("2.50")


def test_two_leg_product():
    assert odds.combined_odds([synthetic_quote("1.50"), synthetic_quote("2.00")]) == Decimal("3.00")


def test_three_leg_product_rounds_to_two_places():
    quotes = [synthetic_quote("1.60"), synthetic_quote("1.70"), synthetic_quote("1.45")]
    assert odds.combined_odds(quotes) == Decimal("3.94")


@pytest.mark.parametrize("price", [None, "", "   ", "abc", 0, -2, "-1.5", 1.0, "1.00"])
def test_invalid_prices_are_rejected(price):
    with pytest.raises(odds.InvalidQuote):
        odds.parse_quote(price, BOOK, STAMP)


@pytest.mark.parametrize("price", [float("nan"), float("inf"), "NaN", "Infinity"])
def test_non_finite_prices_are_rejected(price):
    with pytest.raises(odds.InvalidQuote):
        odds.parse_quote(price, BOOK, STAMP)


def test_boolean_price_is_rejected():
    with pytest.raises(odds.InvalidQuote):
        odds.parse_quote(True, BOOK, STAMP)


def test_missing_quote_makes_the_price_unavailable():
    with pytest.raises(odds.OddsUnavailable):
        odds.combined_odds([synthetic_quote("1.50"), None])


def test_no_quotes_at_all_is_unavailable():
    with pytest.raises(odds.OddsUnavailable):
        odds.combined_odds([])


def test_synthetic_source_can_never_be_combined():
    """A test price must not be able to masquerade as a bookmaker quote."""
    fake = synthetic_quote("3.00", source="synthetic")
    assert fake.is_verified is False
    with pytest.raises(odds.OddsUnavailable):
        odds.combined_odds([fake])


def test_quote_without_bookmaker_or_timestamp_is_not_verified():
    no_book = odds.parse_quote("2.00", "", STAMP)
    no_stamp = odds.parse_quote("2.00", BOOK, "")
    assert no_book.is_verified is False
    assert no_stamp.is_verified is False
    with pytest.raises(odds.OddsUnavailable):
        odds.combined_odds([no_book])


def test_band_lower_boundary_is_inclusive():
    assert odds.in_band(Decimal("2.00")) is True


def test_band_upper_boundary_is_inclusive():
    assert odds.in_band(Decimal("5.00")) is True


def test_below_band_is_rejected():
    assert odds.in_band(Decimal("1.99")) is False


def test_above_band_is_rejected():
    assert odds.in_band(Decimal("5.01")) is False


def test_exact_two_point_zero_from_product_is_in_band():
    """1.25 x 1.60 must land exactly on the boundary, not 2.0000000004."""
    combined = odds.combined_odds([synthetic_quote("1.25"), synthetic_quote("1.60")])
    assert combined == Decimal("2.00")
    assert odds.in_band(combined) is True


def test_exact_five_point_zero_from_product_is_in_band():
    combined = odds.combined_odds([synthetic_quote("2.00"), synthetic_quote("2.50")])
    assert combined == Decimal("5.00")
    assert odds.in_band(combined) is True


def test_evaluate_reports_price_and_verdict():
    result = odds.evaluate([synthetic_quote("1.50"), synthetic_quote("2.00")])
    assert result["combined_odds"] == 3.0
    assert result["in_band"] is True
    assert result["min_combined"] == 2.0
    assert result["max_combined"] == 5.0
