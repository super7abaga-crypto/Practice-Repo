"""
Odds validation for Banker Of The Day.

A quote is a bookmaker price that somebody actually offered. This module has
exactly one job: decide whether a set of quotes is real, complete and inside the
published band.

It deliberately contains NO conversion from probability to odds. 1/p is a fair
price, not a bookmaker price, and using it here would manufacture the very thing
the feature is supposed to verify. Model probabilities enter the system in
banker_selection.py and are never allowed to become prices.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MIN_COMBINED = Decimal("2.00")
MAX_COMBINED = Decimal("5.00")
PRICE_PLACES = Decimal("0.01")

#: The only source value that may qualify an accumulator for publication.
VERIFIED_SOURCE = "bookmaker"


class OddsError(ValueError):
    """Base class for odds problems."""


class InvalidQuote(OddsError):
    """A quote is missing, malformed, or not a usable decimal price."""


class OddsUnavailable(OddsError):
    """One or more legs have no verified quote, so no price can be computed."""


@dataclass(frozen=True)
class Quote:
    """One bookmaker price for one selection."""

    decimal_odds: Decimal
    bookmaker: str
    quoted_at: str
    source: str = VERIFIED_SOURCE

    @property
    def is_verified(self) -> bool:
        """True only for a real, attributed bookmaker quote."""
        return (
            self.source == VERIFIED_SOURCE
            and bool(self.bookmaker and self.bookmaker.strip())
            and bool(self.quoted_at and self.quoted_at.strip())
        )


def parse_quote(raw, bookmaker, quoted_at, source=VERIFIED_SOURCE) -> Quote:
    """Build a Quote from raw input, rejecting anything unusable.

    Rejects None, blank strings, non-numeric values, NaN/infinity, and any
    decimal price at or below 1.00 (a decimal price of 1.00 means certainty,
    which no bookmaker offers and no model may assume).
    """
    if raw is None:
        raise InvalidQuote("price is missing")
    if isinstance(raw, bool):
        raise InvalidQuote("price must be numeric, not boolean")
    if isinstance(raw, str) and not raw.strip():
        raise InvalidQuote("price is blank")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise InvalidQuote(f"price is not a number: {raw!r}")
    if not value.is_finite():
        raise InvalidQuote(f"price is not finite: {raw!r}")
    if value <= Decimal("1.00"):
        raise InvalidQuote(f"decimal price must exceed 1.00, got {value}")
    return Quote(
        decimal_odds=value,
        bookmaker=bookmaker,
        quoted_at=quoted_at,
        source=source,
    )


def combined_odds(quotes) -> Decimal:
    """Multiply the quoted prices and round to the 2dp a bookmaker would show.

    Raises OddsUnavailable if any leg lacks a verified quote, so a missing
    price can never silently behave like 1.00 or like a model estimate.
    """
    quotes = list(quotes)
    if not quotes:
        raise OddsUnavailable("no quotes to combine")
    total = Decimal("1")
    for index, quote in enumerate(quotes, start=1):
        if quote is None:
            raise OddsUnavailable(f"leg {index} has no quote")
        if not quote.is_verified:
            raise OddsUnavailable(
                f"leg {index} is not a verified bookmaker quote "
                f"(source={quote.source!r})"
            )
        total *= quote.decimal_odds
    return total.quantize(PRICE_PLACES, rounding=ROUND_HALF_UP)


def in_band(combined: Decimal) -> bool:
    """Inclusive check against the published 2.00-5.00 requirement."""
    return MIN_COMBINED <= combined <= MAX_COMBINED


def evaluate(quotes) -> dict:
    """Combined price plus the band verdict for one candidate accumulator."""
    combined = combined_odds(quotes)
    return {
        "combined_odds": float(combined),
        "in_band": in_band(combined),
        "min_combined": float(MIN_COMBINED),
        "max_combined": float(MAX_COMBINED),
    }
