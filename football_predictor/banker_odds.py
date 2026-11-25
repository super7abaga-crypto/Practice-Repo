"""
Odds validation for Banker Of The Day.

Two questions are kept strictly apart, because conflating them is how a fake
price gets published:

  1. STRUCTURE    - is this a usable decimal price at all?
  2. AUTHENTICITY - did a real provider actually return it?

A quote can be structurally perfect and still be unauthentic: anyone can write
{"bookmaker": "Some Bookie", "decimal_odds": 1.55}. A label is not evidence.
Only a provider-verification record establishes authenticity, and no provider
client exists in this codebase, so in production nothing is authenticated.

The module contains NO probability-to-odds conversion. 1/p is a fair price, not
a bookmaker price; using it here would manufacture the thing being verified.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MIN_COMBINED = Decimal("2.00")
MAX_COMBINED = Decimal("5.00")
PRICE_PLACES = Decimal("0.01")

#: Verification methods that count as authentic provider confirmation. Nothing
#: in this codebase sets one, so no quote is ever verified in production. A
#: future integration must add its method here deliberately.
ALLOWED_VERIFICATION_METHODS = frozenset({"provider_response"})


class OddsError(ValueError):
    """Base class for odds problems."""


class InvalidQuote(OddsError):
    """A quote is missing, malformed, or not a usable decimal price."""


class OddsUnavailable(OddsError):
    """One or more legs have no usable quote, so no price can be computed."""


class UnverifiedQuote(OddsError):
    """Quotes exist and are well formed, but none is provider-authenticated."""


@dataclass(frozen=True)
class Quote:
    """One price for one selection, with provenance recorded separately.

    `source` is a label describing where the number claims to come from. It is
    NOT evidence. `provider_verified`, `verification_method` and `verified_at`
    are the only things that establish authenticity.
    """

    decimal_odds: Decimal
    bookmaker: str
    quoted_at: str
    source: str = "bookmaker"
    provider_verified: bool = False
    verification_method: str | None = None
    verified_at: str | None = None


def _parse_price(raw) -> Decimal:
    """Coerce a raw price to Decimal, rejecting anything unusable."""
    if raw is None:
        raise InvalidQuote("price is missing")
    if isinstance(raw, bool):
        raise InvalidQuote("price must be numeric, not boolean")
    if isinstance(raw, str) and not raw.strip():
        raise InvalidQuote("price is blank")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise InvalidQuote(f"price is not a number: {raw!r}") from None
    if not value.is_finite():
        raise InvalidQuote(f"price must be finite, got {raw!r}")
    if value <= Decimal("1.00"):
        raise InvalidQuote(f"decimal price must exceed 1.00, got {raw!r}")
    return value


def parse_quote(raw, bookmaker, quoted_at, source="bookmaker") -> Quote:
    """Build an UNVERIFIED quote from raw input.

    Structural checks only. The result is never provider-authenticated, which is
    exactly right: a caller handing us a number proves nothing about it.
    """
    return Quote(
        decimal_odds=_parse_price(raw),
        bookmaker=(bookmaker or "").strip(),
        quoted_at=(quoted_at or "").strip(),
        source=(source or "").strip(),
    )


def structural_problems(quote) -> list[str]:
    """Everything wrong with a quote as a data structure, ignoring provenance."""
    problems = []
    if quote is None:
        return ["quote is missing"]
    try:
        price = _parse_price(quote.decimal_odds)
    except InvalidQuote as exc:
        problems.append(str(exc))
        price = None
    if price is not None and price != price.quantize(PRICE_PLACES):
        problems.append("price has more than two decimal places")
    if not (quote.bookmaker or "").strip():
        problems.append("bookmaker is missing")
    if not (quote.quoted_at or "").strip():
        problems.append("quote timestamp is missing")
    return problems


def is_structurally_valid(quote) -> bool:
    return not structural_problems(quote)


def is_provider_verified(quote) -> bool:
    """True only when a provider verification record backs this quote.

    A `source` label alone is explicitly insufficient.
    """
    if not is_structurally_valid(quote):
        return False
    if not getattr(quote, "provider_verified", False):
        return False
    if quote.verification_method not in ALLOWED_VERIFICATION_METHODS:
        return False
    return bool((quote.verified_at or "").strip())


def combined_odds(quotes) -> Decimal:
    """Product of the quoted decimal prices, rounded to two places.

    This is arithmetic on prices, not a probability model. Every quote must be
    structurally usable; a missing price raises rather than becoming 1.00.
    """
    quotes = list(quotes or [])
    if not quotes:
        raise OddsUnavailable("no quotes supplied")
    product = Decimal("1")
    for quote in quotes:
        problems = structural_problems(quote)
        if problems:
            raise OddsUnavailable("; ".join(problems))
        product *= _parse_price(quote.decimal_odds)
    return product.quantize(PRICE_PLACES, rounding=ROUND_HALF_UP)


def require_provider_verified(quotes) -> None:
    """Raise unless every quote carries a provider verification record."""
    quotes = list(quotes or [])
    if not quotes:
        raise UnverifiedQuote("no quotes supplied")
    unverified = [q for q in quotes if not is_provider_verified(q)]
    if unverified:
        raise UnverifiedQuote(
            f"{len(unverified)} of {len(quotes)} quotes are not provider-verified"
        )


def band_status(combined: Decimal) -> str:
    """Where a combined price sits relative to the published band.

    Returns 'below', 'within' or 'above'. Bounds are inclusive: 2.00 and 5.00
    both qualify.
    """
    value = _parse_price(combined) if not isinstance(combined, Decimal) else combined
    if value < MIN_COMBINED:
        return "below"
    if value > MAX_COMBINED:
        return "above"
    return "within"


def within_band(combined: Decimal) -> bool:
    return band_status(combined) == "within"
