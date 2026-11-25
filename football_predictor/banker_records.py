"""
Publication records, settlement and performance for Banker Of The Day.

Records are append-only. A publication is frozen when written: the selection,
the model probabilities and the quoted prices are never rewritten. Later
information arrives as an appended settlement event, so a published loss stays
visible and cannot be edited into a win.
"""

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import banker_verification
from banker_odds import (
    MAX_COMBINED,
    MIN_COMBINED,
    PRICE_PLACES,
    OddsError,
    OddsUnavailable,
    Quote,
    combined_odds,
    within_band,
)
from banker_selection import MAX_LEGS, MARKETS

PENDING = "pending"
WON = "won"
LOST = "lost"
VOID = "void"
LEG_STATUSES = (PENDING, WON, LOST, VOID)

#: The only fields a settlement event may carry. A settlement event is
#: caller-supplied data that is stored and later published, so its shape is
#: fixed here rather than left open: an extra field is refused at the boundary,
#: not quietly carried into history where a later serializer might publish it.
SETTLEMENT_EVENT_FIELDS = ("at", "leg_statuses")


class RecordError(ValueError):
    """A record is malformed or would break the audit trail."""


def empty_history() -> dict:
    return {"records": []}


def load_history(path) -> dict:
    """Load the history file, or an empty history when it does not exist."""
    path = Path(path)
    if not path.exists():
        return empty_history()
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise RecordError(f"history is unreadable: {exc}")
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
        raise RecordError("history must be an object with a records list")
    return payload


def save_history(path, history) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2, sort_keys=True) + "\n")


def canonical_price(value) -> Decimal:
    """Canonical two-decimal form of a price, using the published rounding rule."""
    try:
        return Decimal(str(value)).quantize(PRICE_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise RecordError(f"price is not a number: {value!r}") from None


def recompute_combined(legs) -> Decimal:
    """Product of the stored leg prices, using banker_odds arithmetic.

    This is the independent recomputation: it reads the individual prices and
    multiplies them itself, so a supplied total cannot vouch for itself.
    """
    quotes = [
        Quote(
            decimal_odds=leg.get("quoted_odds"),
            bookmaker=leg.get("bookmaker", ""),
            quoted_at=leg.get("quoted_at", ""),
        )
        for leg in legs or []
    ]
    return combined_odds(quotes)


def combined_price_problem(record) -> str | None:
    """Why the supplied combined price is not the product of its own legs.

    A record must not carry a total that its legs do not produce. Returning the
    problem rather than raising lets the same check serve both publication and
    read-time revalidation.
    """
    supplied = record.get("combined_odds")
    if supplied is None:
        return "record needs combined odds"
    try:
        expected = recompute_combined(record.get("legs"))
    except OddsUnavailable as exc:
        return f"leg prices are unusable: {exc}"
    if canonical_price(supplied) != expected:
        return (
            f"combined odds {supplied} does not match the product of its "
            f"attested leg prices ({expected})"
        )
    return None


def validate_publication(record, verifier=None) -> None:
    """Refuse to publish anything that is not fully qualified.

    This is the gate that keeps an unverified or out-of-band accumulator out of
    the record, including one whose prices came from a test fixture.
    """
    if not isinstance(record, dict):
        raise RecordError("record must be an object")
    if not record.get("date"):
        raise RecordError("record needs a date")
    legs = record.get("legs")
    if not isinstance(legs, list) or not legs:
        raise RecordError("record needs at least one leg")
    if len(legs) > MAX_LEGS:
        raise RecordError(f"at most {MAX_LEGS} legs are allowed")
    if not record.get("odds_verified"):
        raise RecordError("cannot publish without provider-verified quotes")
    seen = set()
    for leg in legs:
        fixture_id = leg.get("fixture_id")
        if not fixture_id:
            raise RecordError("every leg needs a fixture_id")
        if fixture_id in seen:
            raise RecordError(f"duplicate fixture in one accumulator: {fixture_id}")
        seen.add(fixture_id)
        if leg.get("selection") not in MARKETS:
            raise RecordError(f"unsupported market: {leg.get('selection')!r}")
        if leg.get("quoted_odds") is None:
            raise RecordError("every leg needs a quoted price")
        if not (leg.get("bookmaker") and leg.get("quoted_at")):
            raise RecordError("every leg needs a bookmaker and quote timestamp")
        # A bookmaker name proves nothing, and neither do verification fields
        # written into the record. Only the in-process registry, which no
        # caller can write to, can attest a quote.
        verify = verifier or banker_verification.is_verified
        if not verify(
            fixture_id, leg.get("selection"), leg.get("bookmaker"),
            leg.get("quoted_odds"), leg.get("quoted_at"),
        ):
            raise RecordError(f"leg {fixture_id} has no provider attestation")
    # The total must be the product of the prices that were just attested.
    # Checking this before the band means a fabricated total can never receive
    # a band verdict at all.
    integrity = combined_price_problem(record)
    if integrity is not None:
        raise RecordError(integrity)

    combined = record.get("combined_odds")
    if not within_band(combined):
        raise RecordError(
            f"combined odds {combined} outside {MIN_COMBINED}-{MAX_COMBINED}"
        )
    if record.get("combined_model_probability") is None:
        raise RecordError("record needs the model-implied probability")


def revalidate_stored_record(record, verifier=None) -> tuple:
    """Re-establish provenance for a persisted record before serving it.

    A record on disk is data, not evidence. Anyone who can write the file can
    write a plausible-looking winner: a date, a selection, a price and
    `odds_verified: true`. Serving that as published would launder a forgery
    into the public record, so a stored record must clear exactly the same
    gates as a fresh publication, including re-attestation of every leg by the
    provider registry.

    Returns (ok, reason) and fails closed: when provenance cannot be
    re-established the record is withheld, never presented as published.
    """
    if not isinstance(record, dict):
        return False, "record is not an object"
    try:
        validate_publication(record, verifier=verifier)
    except (RecordError, OddsError) as exc:
        return False, str(exc)
    except Exception as exc:  # malformed data fails closed, never open
        return False, f"record could not be revalidated: {exc}"
    return True, ""


def append_publication(history, record, verifier=None) -> dict:
    """Append a frozen publication. One per date, never replaced."""
    validate_publication(record, verifier=verifier)
    for existing in history["records"]:
        if existing.get("date") == record["date"]:
            raise RecordError(f"already published for {record['date']}")
    stored = dict(record)
    stored.setdefault("settlement_events", [])
    history["records"].append(stored)
    history["records"].sort(key=lambda r: r["date"])
    return history


def append_settlement(history, date, event) -> dict:
    """Append a settlement event. Never mutates the original publication."""
    if not isinstance(event, dict):
        raise RecordError("settlement event must be an object")
    unknown = set(event) - set(SETTLEMENT_EVENT_FIELDS)
    if unknown:
        # A price, a bookmaker name or a nested provider object arriving here
        # would be stored and then published. Refuse it at the boundary.
        raise RecordError(f"unknown settlement event fields: {sorted(unknown)}")
    at = event.get("at")
    if at is not None and not isinstance(at, str):
        raise RecordError("settlement 'at' must be a string")
    statuses = event.get("leg_statuses")
    if not isinstance(statuses, dict) or not statuses:
        raise RecordError("settlement event needs leg_statuses")
    for fixture_id, status in statuses.items():
        if not isinstance(fixture_id, str):
            raise RecordError(f"invalid fixture id: {fixture_id!r}")
        if not isinstance(status, str) or status not in LEG_STATUSES:
            raise RecordError(f"invalid leg status: {status!r}")
    for record in history["records"]:
        if record.get("date") == date:
            known = {leg["fixture_id"] for leg in record["legs"]}
            unknown = set(statuses) - known
            if unknown:
                raise RecordError(f"settlement names unknown fixtures: {sorted(unknown)}")
            clean = {"leg_statuses": dict(statuses)}
            if at is not None:
                clean["at"] = at
            record.setdefault("settlement_events", []).append(clean)
            return history
    raise RecordError(f"no publication for {date}")


def latest_statuses(record) -> dict:
    """Most recent known status for every leg."""
    statuses = {leg["fixture_id"]: PENDING for leg in record["legs"]}
    for event in record.get("settlement_events", []):
        # History is data, and may have been hand-edited or corrupted. A
        # malformed event is skipped rather than allowed to raise.
        if not isinstance(event, dict):
            continue
        leg_statuses = event.get("leg_statuses")
        if not isinstance(leg_statuses, dict):
            continue
        for fixture_id, status in leg_statuses.items():
            if fixture_id in statuses:
                statuses[fixture_id] = status
    return statuses


def settlement_status(record) -> str:
    """Accumulator status.

    Documented rule: any void leg voids the accumulator, because the original
    price can no longer be honoured. Any lost leg loses it. It is won only when
    every leg is won.
    """
    statuses = latest_statuses(record)
    values = list(statuses.values())
    if any(s == VOID for s in values):
        return VOID
    if any(s == LOST for s in values):
        return LOST
    if values and all(s == WON for s in values):
        return WON
    return PENDING


def performance(records) -> dict:
    """Auditable performance summary over published records."""
    records = sorted(records, key=lambda r: r["date"])
    counts = {PENDING: 0, WON: 0, LOST: 0, VOID: 0}
    odds = []
    for record in records:
        counts[settlement_status(record)] += 1
        if record.get("combined_odds") is not None:
            odds.append(record["combined_odds"])
    settled = counts[WON] + counts[LOST]
    win_rate = round(counts[WON] / settled, 4) if settled else None

    best_win = best_loss = current_win = current_loss = 0
    for record in records:
        status = settlement_status(record)
        if status == WON:
            current_win += 1
            current_loss = 0
        elif status == LOST:
            current_loss += 1
            current_win = 0
        else:
            continue
        best_win = max(best_win, current_win)
        best_loss = max(best_loss, current_loss)

    return {
        "total_published": len(records),
        "won": counts[WON],
        "lost": counts[LOST],
        "void": counts[VOID],
        "pending": counts[PENDING],
        "settled": settled,
        "win_rate": win_rate,
        "odds_min": min(odds) if odds else None,
        "odds_max": max(odds) if odds else None,
        "longest_win_streak": best_win,
        "longest_loss_streak": best_loss,
    }
