"""
Provider attestation registry - the trust boundary for bookmaker quotes.

INTERIM APPLICATION-LEVEL CONTROL, NOT CRYPTOGRAPHIC AUTHENTICATION.

This module establishes which quotes a *running application* treats as genuine.
It is an in-process, in-memory control. It does not sign anything, it does not
verify a provider's signature, and it cannot prove to a third party that a price
came from a bookmaker. A determined caller with code execution inside this
process could tamper with it. It exists to stop the ordinary failure mode: a
caller asserting authenticity through ordinary data fields.

See docs/banker-provenance.md. Phase C2 MUST NOT use real odds until it has:
  * a trusted server-side provider integration that fetches prices itself, and
  * a stronger provenance mechanism than this registry (signed provider
    responses, or server-side re-verification at publication time).

Nothing in this module can attest anything in production: no provider adapter is
implemented, and `PRODUCTION_REGISTRY` therefore stays empty for the life of the
process. There is no test hook, no environment flag and no debug entry point
here; the test suite builds its own isolated registry and injects it.
"""

import hashlib
import json
from decimal import Decimal, InvalidOperation


def _fingerprint(fixture_id, selection, bookmaker, price, quoted_at) -> str:
    """Content hash binding a price to one fixture, market and moment.

    Including fixture and selection means a genuine quote for one match cannot
    be reused to authenticate a different one.
    """
    # Prices arrive as Decimal from the odds module and as float from stored
    # records, so canonicalise to two places: 1.5 and Decimal("1.50") must hash
    # identically or a genuine attestation would fail to match its own record.
    try:
        canonical_price = str(Decimal(str(price)).quantize(Decimal("0.01")))
    except (InvalidOperation, TypeError, ValueError):
        canonical_price = str(price)
    payload = json.dumps(
        [str(fixture_id), str(selection), str(bookmaker), canonical_price,
         str(quoted_at)],
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AttestationRegistry:
    """A set of attestations held in memory for one process.

    A registry is populated only by `attest()`, which is meant to be called by a
    trusted provider adapter that has itself just received the prices. Each
    instance is independent: a test registry shares nothing with the production
    one, so seeding a test registry cannot influence the application.
    """

    __slots__ = ("_entries",)

    def __init__(self):
        self._entries: dict[str, dict] = {}

    def attest(self, attestations) -> None:
        """Record quotes that a trusted adapter has just received.

        Callers must be provider adapters. In Phase C1 no adapter exists, so
        the production registry is never populated.
        """
        for item in attestations:
            key = _fingerprint(item["fixture_id"], item["selection"],
                               item["bookmaker"], item["price"],
                               item["quoted_at"])
            self._entries[key] = dict(item)

    def is_verified(self, fixture_id, selection, bookmaker, price,
                    quoted_at) -> bool:
        """True only for a quote this registry actually recorded."""
        return _fingerprint(fixture_id, selection, bookmaker, price,
                            quoted_at) in self._entries

    def __len__(self) -> int:
        return len(self._entries)


#: The registry the running application consults. It stays empty because no
#: provider adapter is implemented and nothing else may attest into it.
PRODUCTION_REGISTRY = AttestationRegistry()


def is_verified(fixture_id, selection, bookmaker, price, quoted_at) -> bool:
    """Whether the production registry holds this exact quote."""
    return PRODUCTION_REGISTRY.is_verified(
        fixture_id, selection, bookmaker, price, quoted_at)
