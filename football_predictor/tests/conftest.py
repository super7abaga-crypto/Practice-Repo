"""Shared test configuration for the Banker Of The Day suite.

The verification registry only accepts registrations when
BANKER_TEST_VERIFICATION=1, which the suite sets here and production never
does. The registry is cleared between tests so attestations cannot leak.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import banker_verification  # noqa: E402


@pytest.fixture(autouse=True)
def verification_registry():
    """Enable the test-only registration hook and isolate it per test."""
    previous = os.environ.get("BANKER_TEST_VERIFICATION")
    os.environ["BANKER_TEST_VERIFICATION"] = "1"
    banker_verification.clear_for_tests()
    try:
        yield banker_verification
    finally:
        # Restore the flag before clearing: a test may have removed it to prove
        # the hook refuses, and clearing needs it set.
        os.environ["BANKER_TEST_VERIFICATION"] = "1"
        banker_verification.clear_for_tests()
        if previous is None:
            os.environ.pop("BANKER_TEST_VERIFICATION", None)
        else:
            os.environ["BANKER_TEST_VERIFICATION"] = previous
