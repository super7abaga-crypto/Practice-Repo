"""Helpers for the storage tests.

The tests need a real PostgreSQL server: constraints, transactions and
`FOR UPDATE` locking are the behaviour under test, so an in-memory fake would
prove nothing. Point `MATCHLAB_TEST_DATABASE_URL` at a disposable database and
the suite runs; leave it unset and the storage tests skip with a clear reason
instead of failing the build.

Isolation: every test gets its own schema (`t_<random>`), created and dropped
around the test, with `search_path` set to it. Two tests can therefore share one
database without seeing each other's rows, and nothing ever touches `public`.
"""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

TEST_DSN_ENV = "MATCHLAB_TEST_DATABASE_URL"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_dsn() -> str | None:
    return os.environ.get(TEST_DSN_ENV) or None


requires_postgres = pytest.mark.skipif(
    test_dsn() is None,
    reason=f"set {TEST_DSN_ENV} to a disposable PostgreSQL database to run storage tests",
)


@contextmanager
def temporary_schema():
    """Yield a connection whose search_path is a throwaway schema."""
    dsn = test_dsn()
    if not dsn:
        pytest.skip(f"{TEST_DSN_ENV} is not set")

    schema = f"t_{uuid.uuid4().hex[:12]}"
    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
    try:
        conn.execute(f'CREATE SCHEMA "{schema}"')
        conn.execute(f'SET search_path TO "{schema}"')
        conn.commit()
        yield conn, schema
    finally:
        try:
            if not conn.closed:
                conn.rollback()
                conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
                conn.commit()
        except psycopg.Error:
            # A test closed or broke the connection deliberately; nothing to drop
            # on a session that is already gone, and the schema is disposable.
            pass
        finally:
            if not conn.closed:
                conn.close()


@pytest.fixture()
def store():
    """A migrated, empty schema with a RatingsRepository bound to it.

    Named `store` rather than `db` because pytest-django registers a `db` fixture
    of its own, which would shadow this one and silently skip the tests.
    """
    from db import migrate as migrations
    from db.repository import RatingsRepository

    with temporary_schema() as (conn, schema):
        migrations.migrate(conn)
        yield RatingsRepository(conn), conn


@pytest.fixture()
def raw_conn(store):
    """The bare connection behind the `store` fixture, for assertions in SQL."""
    repo, _ = store
    return repo.conn


SNAPSHOT = PROJECT_ROOT / "data" / "ratings_snapshot.json"


def load_snapshot() -> dict[str, float]:
    import json

    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))
