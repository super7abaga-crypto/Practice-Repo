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

    It is structurally valid but never provider-verified, because a label is
    not evidence. Nothing here is a real bookmaker quote.
    """
    return odds.parse_quote(price, BOOK, STAMP, source=source)


def verified_fixture_quote(price):
    """TEST ONLY. A quote carrying a provider verification record.

    Used solely to exercise the verified plumbing path. No production code
    constructs one of these.
    """
    base = odds.parse_quote(price, BOOK, STAMP)
    return odds.Quote(
        decimal_odds=base.decimal_odds,
        bookmaker=base.bookmaker,
        quoted_at=base.quoted_at,
        source="bookmaker",
        provider_verified=True,
        verification_method="provider_response",
        verified_at=STAMP,
    )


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


def test_a_bookmaker_label_alone_never_verifies():
    """A `source` label is not evidence of authenticity."""
    labelled = synthetic_quote("3.00", source="bookmaker")
    assert odds.is_structurally_valid(labelled) is True
    assert odds.is_provider_verified(labelled) is False
    with pytest.raises(odds.UnverifiedQuote):
        odds.require_provider_verified([labelled])


def test_quote_without_bookmaker_or_timestamp_is_not_verified():
    no_book = odds.parse_quote("2.00", "", STAMP)
    no_stamp = odds.parse_quote("2.00", BOOK, "")
    assert odds.is_structurally_valid(no_book) is False
    assert odds.is_structurally_valid(no_stamp) is False
    assert odds.is_provider_verified(no_book) is False
    assert odds.is_provider_verified(no_stamp) is False
    with pytest.raises(odds.OddsUnavailable):
        odds.combined_odds([no_book])


def test_band_lower_boundary_is_inclusive():
    assert odds.within_band(Decimal("2.00")) is True


def test_band_upper_boundary_is_inclusive():
    assert odds.within_band(Decimal("5.00")) is True


def test_below_band_is_rejected():
    assert odds.within_band(Decimal("1.99")) is False


def test_above_band_is_rejected():
    assert odds.within_band(Decimal("5.01")) is False


def test_exact_two_point_zero_from_product_is_within_band():
    """1.25 x 1.60 must land exactly on the boundary, not 2.0000000004."""
    combined = odds.combined_odds([synthetic_quote("1.25"), synthetic_quote("1.60")])
    assert combined == Decimal("2.00")
    assert odds.within_band(combined) is True


def test_exact_five_point_zero_from_product_is_within_band():
    combined = odds.combined_odds([synthetic_quote("2.00"), synthetic_quote("2.50")])
    assert combined == Decimal("5.00")
    assert odds.within_band(combined) is True


def test_band_verdict_distinguishes_below_within_and_above():
    """The three verdicts are separate; below must never be reported as above."""
    assert odds.band_status(Decimal("1.99")) == "below"
    assert odds.band_status(Decimal("2.00")) == "within"
    assert odds.band_status(Decimal("5.00")) == "within"
    assert odds.band_status(Decimal("5.01")) == "above"


def test_verified_fixture_quote_passes_verification():
    """The plumbing path works when a verification record is present."""
    quotes = [verified_fixture_quote("1.50"), verified_fixture_quote("2.00")]
    odds.require_provider_verified(quotes)
    assert odds.combined_odds(quotes) == Decimal("3.00")
