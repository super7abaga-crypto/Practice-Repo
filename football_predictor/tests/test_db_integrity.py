"""Integrity tests for the Phase 1 storage layer.

Three guarantees the review asked to be proven rather than asserted:

1. **Transaction ownership.** The repository owns its connection and never
   commits a caller's in-flight work. It refuses instead.
2. **Append-only history.** `rating_updates` rejects UPDATE, DELETE and TRUNCATE
   at the database level, while normal processing keeps inserting rows and a
   failed fixture transaction still rolls back everything.
3. **Snapshot provenance.** A sidecar's effective date only counts when the
   sidecar's checksum matches the exact ratings file being imported.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

pytest.importorskip("psycopg")

from db import repository as repo_module  # noqa: E402
from db.connection import ConnectionNotOwned  # noqa: E402
from db.import_ratings import ImportFileError, import_ratings_file  # noqa: E402
from db.repository import RatingsRepository  # noqa: E402
from db_support import SNAPSHOT, requires_postgres, temporary_schema  # noqa: E402
from db_support import test_dsn as dsn_for_tests  # noqa: E402

pytestmark = requires_postgres

AS_OF = datetime(2026, 8, 1, tzinfo=timezone.utc)
KICKOFF = datetime(2026, 8, 21, 19, 0, tzinfo=timezone.utc)
RATINGS = {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0}


# -- helpers ---------------------------------------------------------------


def _import(repo, ratings=None, as_of=AS_OF):
    return repo.import_baseline(
        ratings or RATINGS,
        source_kind="manual",
        source_path="tests/fixture.json",
        source_sha256="a" * 64,
        baseline_as_of=as_of,
        as_of_source="argument",
        metadata={},
    )


def _apply(repo, fixture_id="fd-1", home_goals=2, away_goals=1, result="home_win"):
    return repo.apply_fixture_result(
        provider_fixture_id=fixture_id,
        competition="PL",
        utc_date=KICKOFF,
        home_team="Arsenal FC",
        away_team="Chelsea FC",
        home_goals=home_goals,
        away_goals=away_goals,
        result=result,
        applied_by="tests",
    )


def _count(conn, table: str) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) AS n FROM {table}")
        return int(cur.fetchone()["n"])


# -- 1. transaction ownership ----------------------------------------------


def test_repository_refuses_a_connection_that_is_not_autocommit():
    with temporary_schema() as (autocommit_conn, schema):
        autocommit_conn.close()

        manual = psycopg.connect(dsn_for_tests(), row_factory=dict_row, autocommit=False)
        try:
            manual.execute(f'SET search_path TO "{schema}"')
            with pytest.raises(ConnectionNotOwned, match="autocommit"):
                RatingsRepository(manual)
        finally:
            manual.close()


def test_repository_refuses_to_commit_a_callers_open_transaction():
    """The finding: an unconditional commit would publish someone else's work."""
    with temporary_schema() as (conn, _schema):
        from db import migrate as migrations

        migrations.migrate(conn)
        repo = RatingsRepository(conn)
        _import(repo)

        # A different caller, same connection, mid-transaction and not committed.
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO teams (canonical_name, display_name) "
            "VALUES ('Caller FC', 'Caller FC')"
        )

        with pytest.raises(ConnectionNotOwned, match="transaction already in progress"):
            _apply(repo)

        # The repository did not commit the caller's row for them.
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM teams WHERE canonical_name = 'Caller FC'")
            assert cur.fetchone()["n"] == 0
        assert _count(conn, "fixtures") == 0
        assert _count(conn, "rating_updates") == 0


def test_the_callers_own_work_still_commits_after_a_refusal():
    with temporary_schema() as (conn, _schema):
        from db import migrate as migrations

        migrations.migrate(conn)
        repo = RatingsRepository(conn)
        _import(repo)

        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO teams (canonical_name, display_name) "
            "VALUES ('Caller FC', 'Caller FC')"
        )
        with pytest.raises(ConnectionNotOwned):
            _apply(repo)

        conn.commit()  # the caller decides, not the repository
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM teams WHERE canonical_name = 'Caller FC'")
            assert cur.fetchone()["n"] == 1
        assert _count(conn, "fixtures") == 0


def test_reads_leave_the_connection_idle_and_writes_still_commit():
    """The durability fix, without borrowing anyone's transaction."""
    with temporary_schema() as (conn, _schema):
        from db import migrate as migrations

        migrations.migrate(conn)
        repo = RatingsRepository(conn)
        _import(repo)

        repo.get_ratings()
        repo.get_rating("Arsenal FC")
        repo.health()
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

        outcome = _apply(repo)
        assert outcome.applied is True
        repo.close()

        fresh = psycopg.connect(dsn_for_tests(), row_factory=dict_row, autocommit=True)
        try:
            fresh.execute(f'SET search_path TO "{_schema}"')
            assert _count(fresh, "fixtures") == 1
            assert _count(fresh, "rating_updates") == 1
        finally:
            fresh.close()


# -- 2. append-only rating history -----------------------------------------


def test_direct_update_of_rating_history_is_rejected(store):
    repo, conn = store
    _import(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="append-only"):
        with conn.cursor() as cur:
            cur.execute("UPDATE rating_updates SET home_rating_after = 9999")

    assert _count(conn, "rating_updates") == 1
    with conn.cursor() as cur:
        cur.execute("SELECT home_rating_after FROM rating_updates")
        assert float(cur.fetchone()["home_rating_after"]) != 9999


def test_direct_delete_of_rating_history_is_rejected(store):
    repo, conn = store
    _import(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="append-only"):
        with conn.cursor() as cur:
            cur.execute("DELETE FROM rating_updates")

    assert _count(conn, "rating_updates") == 1


def test_truncate_of_rating_history_is_rejected(store):
    repo, conn = store
    _import(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="append-only"):
        with conn.cursor() as cur:
            cur.execute("TRUNCATE rating_updates")

    assert _count(conn, "rating_updates") == 1


def test_deleting_a_processed_fixture_cannot_erase_history(store):
    """The fixture delete trigger fires before the cascade can reach history."""
    repo, conn = store
    _import(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="rating history"):
        with conn.cursor() as cur:
            cur.execute("DELETE FROM fixtures WHERE provider_fixture_id = 'fd-1'")

    assert _count(conn, "fixtures") == 1
    assert _count(conn, "rating_updates") == 1


def test_normal_processing_still_inserts_history(store):
    repo, conn = store
    _import(repo)
    outcome = _apply(repo)

    assert outcome.applied is True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT fixture_id, home_rating_before, home_rating_after, "
            "       away_rating_before, away_rating_after, result, home_goals, away_goals "
            "FROM rating_updates"
        )
        row = cur.fetchone()
    assert row["fixture_id"] == outcome.fixture_id
    assert float(row["home_rating_before"]) == 1600.0
    assert float(row["home_rating_after"]) == outcome.home_rating_after
    assert float(row["away_rating_before"]) == 1490.0
    assert float(row["away_rating_after"]) == outcome.away_rating_after
    assert row["result"] == "home_win"
    assert (row["home_goals"], row["away_goals"]) == (2, 1)


def test_a_failed_fixture_transaction_rolls_back_every_related_write(store, monkeypatch):
    repo, conn = store
    _import(repo)
    before = repo.get_ratings()

    def boom(*_args, **_kwargs):
        raise RuntimeError("engine exploded mid-apply")

    monkeypatch.setattr(repo_module, "update_ratings", boom)
    with pytest.raises(RuntimeError):
        _apply(repo)

    assert _count(conn, "fixtures") == 0
    assert _count(conn, "rating_updates") == 0
    assert _count(conn, "fixture_processing") == 0
    assert repo.get_ratings() == before

    monkeypatch.undo()
    assert _apply(repo).applied is True
    assert _count(conn, "fixtures") == 1
    assert _count(conn, "rating_updates") == 1


def test_fixture_and_history_stay_consistent(store):
    repo, conn = store
    _import(repo)
    _apply(repo, "fd-1")
    _apply(repo, "fd-2", home_goals=0, away_goals=0, result="draw")

    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.fixture_id, u.result, u.home_goals, u.away_goals, "
            "       f.result AS fixture_result, f.home_goals AS fixture_home, "
            "       f.away_goals AS fixture_away "
            "FROM rating_updates u JOIN fixtures f ON f.id = u.fixture_id "
            "ORDER BY u.id"
        )
        rows = cur.fetchall()
        cur.execute(
            "SELECT u2.home_rating_before FROM rating_updates u2 ORDER BY u2.id"
        )
        befores = [float(r["home_rating_before"]) for r in cur.fetchall()]

    assert len(rows) == 2
    for row in rows:
        assert row["result"] == row["fixture_result"]
        assert (row["home_goals"], row["away_goals"]) == (row["fixture_home"], row["fixture_away"])

    # The chain is continuous: the second update starts where the first ended.
    with conn.cursor() as cur:
        cur.execute("SELECT home_rating_after FROM rating_updates ORDER BY id")
        afters = [float(r["home_rating_after"]) for r in cur.fetchall()]
    assert befores[1] == afters[0]


def test_history_is_untouched_when_a_correction_is_queued(store):
    repo, conn = store
    _import(repo)
    _apply(repo)
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM rating_updates")
        before = cur.fetchone()

    outcome = _apply(repo, home_goals=4, away_goals=0)
    assert outcome.reason == "correction_pending"

    with conn.cursor() as cur:
        cur.execute("SELECT * FROM rating_updates")
        after = cur.fetchone()
    assert after == before


# -- 3. snapshot checksum --------------------------------------------------


def _write_snapshot(tmp_path: Path, ratings: dict[str, float]) -> tuple[Path, str]:
    path = tmp_path / "ratings_snapshot.json"
    path.write_text(json.dumps(ratings), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def _write_sidecar(tmp_path: Path, payload: dict) -> Path:
    sidecar = tmp_path / "ratings_snapshot.meta.json"
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    return sidecar


def test_a_sidecar_checksum_that_does_not_match_is_refused(store, tmp_path):
    repo, conn = store
    snapshot, _digest = _write_snapshot(tmp_path, {"Arsenal FC": 1600.0})
    _write_sidecar(
        tmp_path,
        {"baseline_as_of": "2026-12-23T13:28:00Z", "snapshot_sha256": "b" * 64},
    )

    with pytest.raises(ImportFileError, match="different snapshot"):
        import_ratings_file(repo, snapshot)

    assert _count(conn, "rating_imports") == 0
    assert _count(conn, "ratings") == 0


def test_a_sidecar_without_a_checksum_is_refused(store, tmp_path):
    repo, conn = store
    snapshot, _digest = _write_snapshot(tmp_path, {"Arsenal FC": 1600.0})
    _write_sidecar(tmp_path, {"baseline_as_of": "2026-12-23T13:28:00Z"})

    with pytest.raises(ImportFileError, match="no snapshot_sha256"):
        import_ratings_file(repo, snapshot)

    assert _count(conn, "rating_imports") == 0


def test_a_replaced_snapshot_invalidates_its_sidecar(store, tmp_path):
    """The exact attack the finding describes: swap the file, keep the date."""
    repo, conn = store
    snapshot, digest = _write_snapshot(tmp_path, {"Arsenal FC": 1600.0})
    _write_sidecar(
        tmp_path,
        {"baseline_as_of": "2026-12-23T13:28:00Z", "snapshot_sha256": digest},
    )

    snapshot.write_text(json.dumps({"Arsenal FC": 1610.0}), encoding="utf-8")

    with pytest.raises(ImportFileError, match="replaced or edited"):
        import_ratings_file(repo, snapshot)

    assert _count(conn, "rating_imports") == 0


def test_a_matching_checksum_is_accepted_and_recorded(store, tmp_path):
    repo, conn = store
    snapshot, digest = _write_snapshot(tmp_path, {"Arsenal FC": 1600.0})
    _write_sidecar(
        tmp_path,
        {"baseline_as_of": "2026-12-23T13:28:00Z", "snapshot_sha256": digest},
    )

    outcome = import_ratings_file(repo, snapshot)
    assert outcome.baseline_as_of == datetime(2026, 12, 23, 13, 28, tzinfo=timezone.utc)

    with conn.cursor() as cur:
        cur.execute("SELECT metadata, source_sha256 FROM rating_imports")
        row = cur.fetchone()
    assert row["source_sha256"] == digest
    assert row["metadata"]["snapshot_sha256"] == digest
    assert row["metadata"]["checksum_verified"] is True
    assert row["metadata"]["as_of_sidecar"] == "ratings_snapshot.meta.json"


def test_the_shipped_sidecar_matches_the_shipped_snapshot(store):
    """The real pair in data/ must verify, or the importer is unusable."""
    repo, conn = store
    outcome = import_ratings_file(repo, SNAPSHOT)

    digest = hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest()
    with conn.cursor() as cur:
        cur.execute("SELECT metadata FROM rating_imports WHERE id = %s", (outcome.import_id,))
        metadata = cur.fetchone()["metadata"]
    assert metadata["snapshot_sha256"] == digest
    assert metadata["checksum_verified"] is True
    assert metadata["as_of_source"] == "sidecar"


def test_an_operator_supplied_date_does_not_need_a_sidecar(store, tmp_path):
    """An explicit --as-of is a deliberate assertion by the operator."""
    repo, conn = store
    snapshot, _digest = _write_snapshot(tmp_path, {"Arsenal FC": 1600.0})

    outcome = import_ratings_file(repo, snapshot, as_of="2026-09-01T00:00:00Z")
    assert outcome.baseline_as_of == datetime(2026, 9, 1, tzinfo=timezone.utc)

    with conn.cursor() as cur:
        cur.execute("SELECT metadata, as_of_source FROM rating_imports")
        row = cur.fetchone()
    assert row["as_of_source"] == "argument"
    assert row["metadata"]["checksum_verified"] is False
