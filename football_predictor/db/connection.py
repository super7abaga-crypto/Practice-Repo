"""db.connection — where the database URL comes from and how connections fail.

Two rules this module exists to enforce:

1. **No credentials in code.** The DSN is read from the environment
   (`MATCHLAB_DATABASE_URL`, falling back to `DATABASE_URL`, which is the name
   Render injects). Nothing is defaulted to a local database, because a silent
   fallback is how development data ends up in production.

2. **A database problem is never a silent default.** If the URL is missing or the
   server cannot be reached, callers get `DatabaseUnavailable`. They must not
   fall back to 1500-rated teams: a prediction built on invented ratings is
   worse than an honest error.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

ENV_VARS = ("MATCHLAB_DATABASE_URL", "DATABASE_URL")


class DatabaseError(RuntimeError):
    """Base class for storage-layer failures that callers must handle."""


class DatabaseNotConfigured(DatabaseError):
    """No database URL is present in the environment."""


class DatabaseUnavailable(DatabaseError):
    """A URL exists but the database could not be reached or queried."""


class ConnectionNotOwned(DatabaseError):
    """A connection carries work the repository must not commit on someone's behalf.

    The repository is the unit of atomicity. If a caller hands over a connection
    that already has an uncommitted transaction open, committing it would publish
    the caller's half-finished work as a side effect of a rating write. Refusing
    is the only safe answer.
    """


@dataclass(frozen=True)
class ConnectionInfo:
    """A safe summary of a DSN, with the password stripped."""

    host: str
    port: int
    database: str
    user: str
    env_var: str


def database_url(env: dict[str, str] | None = None) -> tuple[str, str]:
    """Return (dsn, env_var_name) or raise DatabaseNotConfigured."""
    environ = os.environ if env is None else env
    for name in ENV_VARS:
        value = environ.get(name)
        if value:
            return value, name
    raise DatabaseNotConfigured(
        "No database URL configured. Set MATCHLAB_DATABASE_URL (or DATABASE_URL)."
    )


def describe(dsn: str, env_var: str = "") -> ConnectionInfo:
    """Summarise a DSN without exposing the password."""
    try:
        parsed = psycopg.conninfo.conninfo_to_dict(dsn)
    except psycopg.ProgrammingError as exc:  # malformed DSN
        raise DatabaseNotConfigured(f"Malformed database URL: {exc}") from exc
    return ConnectionInfo(
        host=str(parsed.get("host", "")),
        port=int(parsed.get("port", 5432)),
        database=str(parsed.get("dbname", "")),
        user=str(parsed.get("user", "")),
        env_var=env_var,
    )


def connect(dsn: str | None = None, *, autocommit: bool = True) -> psycopg.Connection:
    """Open a connection, translating driver errors into our own.

    Callers always get a connection in a known state or an exception from this
    module; they never get a half-open handle or a silent None.

    Autocommit is the default because it is what makes transaction ownership
    unambiguous: a read cannot leave an implicit transaction behind, so a later
    `with conn.transaction()` really is a transaction rather than a savepoint,
    and nothing outside an explicit block is ever committed implicitly. The
    repository refuses connections opened with autocommit off.
    """
    if dsn is None:
        dsn, _ = database_url()
    try:
        return psycopg.connect(dsn, row_factory=dict_row, autocommit=autocommit)
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable(f"Could not connect to the database: {exc}") from exc


def is_alive(conn: psycopg.Connection) -> bool:
    """Cheap liveness probe used by health checks and the CLI."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True
    except (psycopg.Error, psycopg.OperationalError):
        return False
