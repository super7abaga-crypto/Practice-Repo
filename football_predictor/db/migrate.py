"""db.migrate — a tiny, boring migration runner.

Deliberately small: numbered `.sql` files in `db/schema/`, applied in filename
order, each inside its own transaction, with the version and a SHA-256 checksum
recorded in `schema_migrations`.

What it guarantees:

* A migration either fully applies or does not apply at all.
* Two processes cannot migrate at once (a Postgres advisory lock is held for the
  whole run), so a retried cron job cannot half-apply the schema.
* Editing an already-applied file is an error rather than a silent divergence
  between environments: the checksum is compared on every run.

What it deliberately does not do: roll back, generate SQL, or touch data. A
destructive change needs its own reviewed migration file.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import psycopg

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
MIGRATION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    TEXT PRIMARY KEY,
    checksum   TEXT        NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""
ADVISORY_LOCK_KEY = 841173022  # arbitrary but stable: "matchlab migrations"


class MigrationError(RuntimeError):
    """A migration is missing, edited after being applied, or failed to run."""


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path
    sql: str
    checksum: str


@dataclass(frozen=True)
class MigrationResult:
    applied: tuple[str, ...]
    already_applied: tuple[str, ...]

    @property
    def changed(self) -> bool:
        return bool(self.applied)


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def discover(schema_dir: Path | None = None) -> list[Migration]:
    """Return every migration file, ordered by filename."""
    directory = schema_dir or SCHEMA_DIR
    if not directory.is_dir():
        raise MigrationError(f"Migration directory not found: {directory}")

    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        sql = path.read_text(encoding="utf-8")
        migrations.append(
            Migration(
                version=path.stem,
                path=path,
                sql=sql,
                checksum=_checksum(sql),
            )
        )

    if not migrations:
        raise MigrationError(f"No migration files in {directory}")

    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise MigrationError(f"Duplicate migration versions: {versions}")

    # 0001_a.sql and 0001_b.sql are two different migrations wearing the same
    # number; applying both in filename order is not a decision to make by
    # accident, so refuse instead of guessing.
    numbers: dict[str, str] = {}
    for migration in migrations:
        prefix = migration.version.split("_", 1)[0]
        if prefix in numbers:
            raise MigrationError(
                f"Duplicate migration number: {numbers[prefix]} and {migration.version} share the "
                f"number {prefix}; renumber one of them"
            )
        numbers[prefix] = migration.version
    return migrations


def _applied(conn: psycopg.Connection) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version, checksum FROM schema_migrations")
        return {row["version"]: row["checksum"] for row in cur.fetchall()}


def migrate(conn: psycopg.Connection, schema_dir: Path | None = None) -> MigrationResult:
    """Apply pending migrations. Safe to call on every boot."""
    migrations = discover(schema_dir)

    # Serialise concurrent runners. The lock is released when the session ends.
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
    try:
        with conn.cursor() as cur:
            cur.execute(MIGRATION_TABLE_SQL)
        conn.commit()

        applied = _applied(conn)
        newly_applied: list[str] = []

        for migration in migrations:
            if migration.version in applied:
                if applied[migration.version] != migration.checksum:
                    raise MigrationError(
                        f"{migration.version} was already applied but its file has changed "
                        f"(recorded {applied[migration.version][:12]}, now {migration.checksum[:12]}). "
                        "Add a new migration instead of editing an applied one."
                    )
                continue

            try:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(migration.sql)
                        cur.execute(
                            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                            (migration.version, migration.checksum),
                        )
            except psycopg.Error as exc:
                raise MigrationError(f"{migration.version} failed: {exc}") from exc
            newly_applied.append(migration.version)

        return MigrationResult(
            applied=tuple(newly_applied),
            already_applied=tuple(sorted(applied)),
        )
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
            conn.commit()
        except psycopg.Error:
            # The connection is going away; the lock dies with the session.
            pass


def pending(conn: psycopg.Connection, schema_dir: Path | None = None) -> list[str]:
    """Versions on disk that are not yet applied."""
    migrations = discover(schema_dir)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT to_regclass('schema_migrations') IS NOT NULL AS present"
        )
        if not cur.fetchone()["present"]:
            return [m.version for m in migrations]
    applied = _applied(conn)
    return [m.version for m in migrations if m.version not in applied]
