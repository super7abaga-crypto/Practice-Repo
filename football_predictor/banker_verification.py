"""
Provider verification registry - the trust boundary for bookmaker quotes.

A quote is authentic ONLY if a trusted server-side provider adapter recorded it
here after actually receiving it from the provider. Nothing else counts:

  * fields on a Quote object are ignored (they no longer exist);
  * fields on a stored record are ignored;
  * a caller asserting provider_verified=True achieves nothing.

Why a registry rather than a flag: any boolean that a caller can set is a
boolean a caller can forge. Trust has to live somewhere the caller cannot
write, so it lives in this process's memory, keyed by the exact quote content.

No provider adapter exists in this codebase. The registry is therefore empty in
every production process and no quote can ever be published. A future adapter
must add its registration call inside this module, deliberately, with review.
"""

import hashlib
import json
import os
from decimal import Decimal, InvalidOperation

#: Environment variable that unlocks the test-only registration hook. The test
#: suite sets it; production does not, so the hook raises there.
_TEST_FLAG = "BANKER_TEST_VERIFICATION"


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


def _build():
    """Create the registry. The token lives in this closure only."""
    token = object()
    store: dict[str, dict] = {}

    def register(adapter_token, attestations):
        if adapter_token is not token:
            raise PermissionError(
                "only a trusted provider adapter may register quotes"
            )
        for item in attestations:
            key = _fingerprint(item["fixture_id"], item["selection"],
                               item["bookmaker"], item["price"], item["quoted_at"])
            store[key] = dict(item)

    def is_verified(fixture_id, selection, bookmaker, price, quoted_at) -> bool:
        return _fingerprint(fixture_id, selection, bookmaker, price,
                            quoted_at) in store

    def register_for_tests(attestations):
        """TEST ONLY. Refuses to run unless the test flag is set."""
        if os.environ.get(_TEST_FLAG) != "1":
            raise RuntimeError(
                "register_for_tests is disabled: it must never populate the "
                "registry in a production process"
            )
        register(token, attestations)

    def clear_for_tests():
        if os.environ.get(_TEST_FLAG) != "1":
            raise RuntimeError("clear_for_tests is disabled outside tests")
        store.clear()

    return is_verified, register_for_tests, clear_for_tests


is_verified, register_for_tests, clear_for_tests = _build()
