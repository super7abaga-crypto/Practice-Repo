"""Test isolation for the Banker Of The Day verification registry.

The production module contains NO test hook, no environment flag and no debug
entry point. Instead the suite substitutes the registry object for the duration
of each test, so seeding one test can neither leak into another test nor into
the application. All test-only machinery lives here and in tests/support.py.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import banker_verification  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_registry(monkeypatch):
    """Install a fresh, empty attestation registry for every test."""
    fresh = banker_verification.AttestationRegistry()
    monkeypatch.setattr(banker_verification, "PRODUCTION_REGISTRY", fresh)
    return fresh


# Storage fixtures (Phase 1). Guarded so the suite still runs when the optional
# psycopg dependency is absent: in that case the storage tests skip themselves.
try:
    from db_support import raw_conn, store  # noqa: F401
except ImportError:  # pragma: no cover - psycopg not installed
    pass
