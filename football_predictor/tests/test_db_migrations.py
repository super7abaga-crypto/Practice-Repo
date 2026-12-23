"""Migration tests: applied once, checksummed, and safe to re-run."""

import shutil
from pathlib import Path

import pytest

pytest.importorskip("psycopg")

from db import migrate as migrations
from db_support import requires_postgres, temporary_schema

pytestmark = requires_postgres


def _tables(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema()"
        )
        return {row["table_name"] for row in cur.fetchall()}


def test_discover_finds_numbered_migrations():
    found = migrations.discover()
    assert found, "no migration files found"
    assert found[0].version.startswith("0001")
    versions = [m.version for m in found]
    assert versions == sorted(versions)
    assert all(len(m.checksum) == 64 for m in found)


def test_migrate_creates_every_table():
    with temporary_schema() as (conn, _):
        result = migrations.migrate(conn)
        assert result.applied, "first run should apply migrations"
        tables = _tables(conn)
        assert {
            "schema_migrations",
            "teams",
            "ratings",
            "rating_imports",
            "fixtures",
            "rating_updates",
            "fixture_processing",
            "fixture_corrections",
        } <= tables


def test_migrate_is_idempotent():
    with temporary_schema() as (conn, _):
        first = migrations.migrate(conn)
        second = migrations.migrate(conn)
        assert first.applied
        assert second.applied == ()
        assert set(second.already_applied) == set(first.applied)
        assert not second.changed


def test_pending_lists_unapplied_versions():
    with temporary_schema() as (conn, _):
        assert migrations.pending(conn) == [m.version for m in migrations.discover()]
        migrations.migrate(conn)
        assert migrations.pending(conn) == []


def test_editing_an_applied_migration_is_refused():
    """A changed file must fail loudly instead of silently diverging."""
    with temporary_schema() as (conn, schema):
        migrations.migrate(conn)

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE schema_migrations SET checksum = %s WHERE version = %s",
                ("0" * 64, "0001_initial"),
            )
        conn.commit()

        with pytest.raises(migrations.MigrationError, match="already applied but its file has changed"):
            migrations.migrate(conn)


def test_migration_error_wraps_bad_sql(tmp_path: Path):
    bad_dir = tmp_path / "schema"
    bad_dir.mkdir()
    (bad_dir / "0001_broken.sql").write_text("CREATE TABLE oops (id INT", encoding="utf-8")

    with temporary_schema() as (conn, _):
        with pytest.raises(migrations.MigrationError, match="failed"):
            migrations.migrate(conn, schema_dir=bad_dir)


def test_failed_migration_leaves_no_partial_schema(tmp_path: Path):
    bad_dir = tmp_path / "schema"
    bad_dir.mkdir()
    (bad_dir / "0001_partial.sql").write_text(
        "CREATE TABLE half_done (id INT); SELECT this_function_does_not_exist();",
        encoding="utf-8",
    )

    with temporary_schema() as (conn, _):
        with pytest.raises(migrations.MigrationError):
            migrations.migrate(conn, schema_dir=bad_dir)
        assert "half_done" not in _tables(conn)


def test_missing_migration_directory_is_an_error(tmp_path: Path):
    with pytest.raises(migrations.MigrationError, match="not found"):
        migrations.discover(tmp_path / "does-not-exist")


def test_duplicate_versions_are_rejected(tmp_path: Path):
    schema_dir = tmp_path / "schema"
    schema_dir.mkdir()
    (schema_dir / "0001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (schema_dir / "0001_b.sql").write_text("SELECT 2;", encoding="utf-8")
    with pytest.raises(migrations.MigrationError, match="Duplicate"):
        migrations.discover(schema_dir)


def test_real_schema_directory_is_untouched_by_tests():
    """Guard: the fixtures must never write to the repository's schema dir."""
    original = {p.name for p in migrations.SCHEMA_DIR.glob("*.sql")}
    with temporary_schema() as (conn, _):
        migrations.migrate(conn)
    assert {p.name for p in migrations.SCHEMA_DIR.glob("*.sql")} == original


def test_schema_copy_is_independent(tmp_path: Path):
    """Sanity check that a temp copy can be migrated without touching the real one."""
    target = tmp_path / "schema"
    shutil.copytree(migrations.SCHEMA_DIR, target)
    with temporary_schema() as (conn, _):
        result = migrations.migrate(conn, schema_dir=target)
        assert result.applied
