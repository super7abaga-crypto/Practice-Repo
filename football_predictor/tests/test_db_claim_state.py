"""Claim-state regression tests (review finding F1).

The exactly-once gate used to treat *any* existing `fixture_processing` row as
"already applied". The schema allows `skipped` and `failed`, so a fixture whose
earlier attempt never counted could be reported as applied, left out of the
updater's retry list, and never processed.

What these tests pin down:

* only an `applied` claim means "already processed";
* a `failed` or `skipped` claim is taken over by a retry;
* a retry moves the ratings exactly once, with one history row;
* a duplicate replay after success still changes nothing;
* two concurrent retries still apply exactly once;
* a retry that fails again leaves the claim retryable rather than marked applied.
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

pytest.importorskip("psycopg")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from db.connection import DatabaseUnavailable  # noqa: E402
from db.repository import RatingsRepository  # noqa: E402
from db_support import requires_postgres, temporary_schema  # noqa: E402
from db_support import test_dsn as dsn_for_tests  # noqa: E402

pytestmark = requires_postgres

AS_OF = datetime(2026, 8, 1, tzinfo=timezone.utc)
KICKOFF = datetime(2026, 9, 1, 15, 0, tzinfo=timezone.utc)
RATINGS = {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0, "Control FC": 1600.0, "Rival FC": 1490.0}


def _import(repo):
    return repo.import_baseline(
        RATINGS,
        source_kind="manual",
        source_path="tests/claim_state.json",
        source_sha256="f" * 64,
        baseline_as_of=AS_OF,
    )


def _store_fixture(
    conn,
    provider_fixture_id="fd-1",
    home="Arsenal FC",
    away="Chelsea FC",
    home_goals=2,
    away_goals=1,
    result="home_win",
    kickoff=KICKOFF,
):
    """A finished fixture row that has not been counted yet."""
    conn.execute(
        "INSERT INTO fixtures (provider_fixture_id, competition, utc_date, status, "
        "  home_team_id, away_team_id, home_goals, away_goals, result) "
        "SELECT %s, 'PL', %s, 'FINISHED', "
        "  (SELECT id FROM teams WHERE canonical_name = %s), "
        "  (SELECT id FROM teams WHERE canonical_name = %s), %s, %s, %s",
        (provider_fixture_id, kickoff, home, away, home_goals, away_goals, result),
    )
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM fixtures WHERE provider_fixture_id = %s", (provider_fixture_id,)
        )
        return int(cur.fetchone()["id"])


def _claim(conn, fixture_id, status, error=None):
    conn.execute(
        "INSERT INTO fixture_processing (fixture_id, status, attempts, last_error) "
        "VALUES (%s, %s, %s, %s)",
        (fixture_id, status, 1, error),
    )


def _apply(repo, provider_fixture_id="fd-1", home="Arsenal FC", away="Chelsea FC",
           home_goals=2, away_goals=1, result="home_win", kickoff=KICKOFF):
    return repo.apply_fixture_result(
        provider_fixture_id=provider_fixture_id,
        competition="PL",
        utc_date=kickoff,
        home_team=home,
        away_team=away,
        home_goals=home_goals,
        away_goals=away_goals,
        result=result,
        applied_by="tests",
    )


def _history(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.home_rating_before, u.home_rating_after, "
            "       u.away_rating_before, u.away_rating_after, "
            "       f.provider_fixture_id "
            "FROM rating_updates u JOIN fixtures f ON f.id = u.fixture_id ORDER BY u.id"
        )
        return cur.fetchall()


def _claim_row(conn, fixture_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status, attempts, last_error FROM fixture_processing WHERE fixture_id = %s",
            (fixture_id,),
        )
        return cur.fetchone()


# -- a failed claim is retryable -------------------------------------------


def test_a_failed_claim_is_retried_and_applied(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")

    outcome = _apply(repo)

    assert outcome.applied is True
    assert outcome.reason == "applied"
    assert outcome.retried is True
    assert _claim_row(conn, fixture_id)["status"] == "applied"
    assert len(_history(conn)) == 1


def test_a_skipped_claim_is_retried_and_applied(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "skipped")

    outcome = _apply(repo)

    assert outcome.applied is True
    assert outcome.retried is True
    assert _claim_row(conn, fixture_id)["status"] == "applied"
    assert len(_history(conn)) == 1


def test_a_successful_retry_records_the_attempt(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")

    _apply(repo)

    row = _claim_row(conn, fixture_id)
    assert row["status"] == "applied"
    assert row["attempts"] == 2  # the failed attempt plus this one
    assert row["last_error"] is None  # cleared, so it no longer reads as broken


def test_a_first_attempt_is_not_reported_as_a_retry(store):
    repo, conn = store
    _import(repo)
    _store_fixture(conn)

    outcome = _apply(repo)

    assert outcome.applied is True
    assert outcome.retried is False
    assert _claim_row(conn, outcome.fixture_id)["attempts"] == 1


def test_a_retry_moves_ratings_exactly_as_a_first_attempt_would(store):
    """The failed attempt left no trace in the ratings, so the retry is the first."""
    repo, conn = store
    _import(repo)
    retried_id = _store_fixture(conn, "fd-retried", "Arsenal FC", "Chelsea FC")
    _claim(conn, retried_id, "failed", "provider timeout")
    _store_fixture(conn, "fd-control", "Control FC", "Rival FC")

    retried = _apply(repo, "fd-retried", "Arsenal FC", "Chelsea FC")
    control = _apply(repo, "fd-control", "Control FC", "Rival FC")

    assert retried.applied is True and control.applied is True
    assert retried.home_rating_before == control.home_rating_before == 1600.0
    assert retried.home_rating_after == control.home_rating_after
    assert retried.away_rating_after == control.away_rating_after
    assert repo.get_rating("Arsenal FC") == repo.get_rating("Control FC")
    assert len(_history(conn)) == 2


# -- an applied claim is final ---------------------------------------------


def test_duplicate_replay_after_success_changes_nothing(store):
    repo, conn = store
    _import(repo)
    _store_fixture(conn)
    first = _apply(repo)
    ratings_after = repo.get_ratings()

    replay = _apply(repo)

    assert first.applied is True
    assert replay.applied is False
    assert replay.reason == "already_applied"
    assert replay.retried is False
    assert repo.get_ratings() == ratings_after
    assert len(_history(conn)) == 1


def test_an_applied_claim_cannot_be_taken_over(store):
    """Even if a caller reaches the gate directly, `applied` is not a retry state."""
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "applied")

    outcome = _apply(repo)

    assert outcome.applied is False
    assert outcome.reason == "already_applied"
    assert _claim_row(conn, fixture_id)["attempts"] == 1
    assert _history(conn) == []


def test_a_correction_after_a_retry_is_still_queued_not_written(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")
    _apply(repo)

    corrected = _apply(repo, home_goals=5, away_goals=0)

    assert corrected.reason == "correction_pending"
    assert len(_history(conn)) == 1  # the applied row, untouched
    assert repo.get_rating("Arsenal FC") == float(_history(conn)[0]["home_rating_after"])


# -- concurrency -----------------------------------------------------------


def test_concurrent_retries_apply_exactly_once(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")
    _close_conn = conn
    schema = conn.execute("SELECT current_schema() AS s").fetchone()["s"]

    outcomes: list[str] = []
    errors: list[str] = []
    start = threading.Barrier(2)

    def worker():
        worker_conn = psycopg.connect(dsn_for_tests(), row_factory=dict_row, autocommit=True)
        try:
            worker_conn.execute(f'SET search_path TO "{schema}", public')
            worker_repo = RatingsRepository(worker_conn)
            start.wait(timeout=10)
            result = _apply(worker_repo)
            outcomes.append(result.reason)
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertion below
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            worker_conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert sorted(outcomes) == ["already_applied", "applied"]
    assert len(_history(conn)) == 1

    with conn.cursor() as cur:
        cur.execute("SELECT matches_applied FROM ratings WHERE team_id = "
                    "(SELECT id FROM teams WHERE canonical_name = 'Arsenal FC')")
        assert cur.fetchone()["matches_applied"] == 1

    final = repo.get_ratings()
    replay = _apply(repo)
    assert replay.reason == "already_applied"
    assert repo.get_ratings() == final


def test_a_retry_that_fails_again_stays_retryable(store, monkeypatch):
    """The claim upgrade is part of the same transaction, so a failure undoes it."""
    from db import repository as repo_module

    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")

    def boom(*_args, **_kwargs):
        raise RuntimeError("engine exploded mid-retry")

    monkeypatch.setattr(repo_module, "update_ratings", boom)
    with pytest.raises(RuntimeError):
        _apply(repo)

    row = _claim_row(conn, fixture_id)
    assert row["status"] == "failed"
    assert row["last_error"] == "provider timeout"
    assert row["attempts"] == 1
    assert _history(conn) == []
    assert repo.get_rating("Arsenal FC") == 1600.0

    monkeypatch.undo()
    outcome = _apply(repo)
    assert outcome.applied is True
    assert len(_history(conn)) == 1


# -- the updater's retry list agrees with the gate -------------------------


def test_failed_and_skipped_fixtures_are_offered_to_the_updater(store):
    repo, conn = store
    _import(repo)
    failed_id = _store_fixture(conn, "fd-failed")
    _claim(conn, failed_id, "failed", "provider timeout")
    skipped_id = _store_fixture(conn, "fd-skipped", "Control FC", "Rival FC")
    _claim(conn, skipped_id, "skipped")

    offered = {row["provider_fixture_id"] for row in repo.unprocessed_fixtures_after_baseline()}

    assert offered == {"fd-failed", "fd-skipped"}


def test_applied_fixtures_are_not_offered_to_the_updater(store):
    repo, conn = store
    _import(repo)
    _store_fixture(conn)
    _apply(repo)

    assert repo.unprocessed_fixtures_after_baseline() == []


def test_only_applied_claims_count_as_processed(store):
    repo, conn = store
    _import(repo)
    applied_id = _store_fixture(conn, "fd-applied")
    _claim(conn, applied_id, "applied")
    failed_id = _store_fixture(conn, "fd-failed", "Control FC", "Rival FC")
    _claim(conn, failed_id, "failed", "provider timeout")

    assert repo.processed_fixture_ids() == {"fd-applied"}


def test_a_retried_fixture_leaves_the_retry_list(store):
    repo, conn = store
    _import(repo)
    fixture_id = _store_fixture(conn)
    _claim(conn, fixture_id, "failed", "provider timeout")
    assert len(repo.unprocessed_fixtures_after_baseline()) == 1

    _apply(repo)

    assert repo.unprocessed_fixtures_after_baseline() == []
    assert repo.processed_fixture_ids() == {"fd-1"}
