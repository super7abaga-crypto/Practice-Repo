"""Corrections, fixture immutability and baseline cutoff enforcement.

These are the regression tests for the PR #12 review findings:

1. A fixture that has already moved ratings must never be silently overwritten.
   A difference is queued for review, and the stored fixture, its rating history
   and the ratings themselves all stay exactly as they were.
2. A baseline import must record the snapshot's own effective date, and a fixture
   on or before that cutoff must be refused rather than applied twice.
"""

import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

pytest.importorskip("psycopg")

from db.import_ratings import ImportFileError, import_ratings_file
from db.repository import FixtureBeforeBaseline
from db.validation import ValidationError
from db_support import SNAPSHOT, requires_postgres

pytestmark = requires_postgres

KICKOFF = datetime(2026, 8, 21, 19, 0, tzinfo=timezone.utc)
BASELINE = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)


def _seed(repo, as_of=BASELINE, ratings=None):
    return repo.import_baseline(
        ratings or {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0},
        source_kind="snapshot",
        source_path="tests/fixture.json",
        source_sha256="b" * 64,
        baseline_as_of=as_of,
        as_of_source="argument",
    )


def _apply(repo, fixture_id="fd-1", **overrides):
    payload = dict(
        provider_fixture_id=fixture_id,
        competition="PL",
        season="2026",
        matchday=1,
        utc_date=KICKOFF,
        home_team="Arsenal FC",
        away_team="Chelsea FC",
        home_goals=3,
        away_goals=0,
        result="home_win",
        applied_by="pytest",
    )
    payload.update(overrides)
    return repo.apply_fixture_result(**payload)


def _fixture_row(repo, provider_fixture_id="fd-1"):
    with repo.conn.cursor() as cur:
        cur.execute(
            "SELECT f.*, ht.canonical_name AS home_name, at.canonical_name AS away_name "
            "FROM fixtures f JOIN teams ht ON ht.id = f.home_team_id "
            "JOIN teams at ON at.id = f.away_team_id "
            "WHERE f.provider_fixture_id = %s",
            (provider_fixture_id,),
        )
        return cur.fetchone()


# -- 1. corrected fixtures -------------------------------------------------


def test_corrected_score_is_queued_not_written(store):
    repo, conn = store
    _seed(repo)
    assert _apply(repo).applied is True
    before_row = _fixture_row(repo)
    before_ratings = repo.get_ratings()
    before_history = repo.get_history()

    outcome = _apply(repo, home_goals=1, away_goals=0)

    assert outcome.applied is False
    assert outcome.reason == "correction_pending"
    assert outcome.changed_fields == ("home_goals",)
    assert outcome.correction_id is not None

    after_row = _fixture_row(repo)
    assert after_row["home_goals"] == before_row["home_goals"] == 3
    assert repo.get_ratings() == before_ratings
    assert repo.get_history() == before_history

    corrections = repo.list_corrections()
    assert len(corrections) == 1
    assert corrections[0].status == "pending"
    assert corrections[0].changed_fields == ("home_goals",)
    with conn.cursor() as cur:
        cur.execute("SELECT stored, incoming FROM fixture_corrections")
        row = cur.fetchone()
    assert row["stored"]["home_goals"] == 3
    assert row["incoming"]["home_goals"] == 1


def test_corrected_result_is_queued_not_written(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    ratings = repo.get_ratings()

    outcome = _apply(repo, home_goals=1, away_goals=1, result="draw")

    assert outcome.reason == "correction_pending"
    assert set(outcome.changed_fields) == {"home_goals", "away_goals", "result"}
    assert repo.get_ratings() == ratings
    assert _fixture_row(repo)["result"] == "home_win"


def test_changed_participating_team_is_queued_not_written(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    ratings = repo.get_ratings()

    outcome = _apply(repo, away_team="Coventry City FC")

    assert outcome.reason == "correction_pending"
    assert "away_team_id" in outcome.changed_fields
    assert repo.get_ratings() == ratings
    assert _fixture_row(repo)["away_name"] == "Chelsea FC"


def test_changed_kickoff_is_queued_not_written(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    original = _fixture_row(repo)["utc_date"]

    outcome = _apply(repo, utc_date=KICKOFF + timedelta(hours=3))

    assert outcome.reason == "correction_pending"
    assert outcome.changed_fields == ("utc_date",)
    assert _fixture_row(repo)["utc_date"] == original


def test_identical_refetch_is_not_a_correction(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    ratings = repo.get_ratings()

    outcome = _apply(repo)

    assert outcome.applied is False
    assert outcome.reason == "already_applied"
    assert outcome.changed_fields == ()
    assert repo.list_corrections() == []
    assert repo.get_ratings() == ratings


def test_the_same_correction_is_recorded_once(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)

    first = _apply(repo, home_goals=2)
    second = _apply(repo, home_goals=2)

    assert first.correction_id == second.correction_id
    assert second.reason == "correction_pending"
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM fixture_corrections")
        assert cur.fetchone()["n"] == 1


def test_a_second_different_correction_is_recorded_separately(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)
    _apply(repo, home_goals=2)
    _apply(repo, home_goals=1)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM fixture_corrections")
        assert cur.fetchone()["n"] == 2


def test_rating_history_is_untouched_by_a_correction(store):
    repo, conn = store
    _seed(repo)
    first = _apply(repo)
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM rating_updates")
        before = cur.fetchone()

    _apply(repo, home_goals=0, away_goals=4, result="away_win")

    with conn.cursor() as cur:
        cur.execute("SELECT * FROM rating_updates")
        after = cur.fetchone()
        cur.execute("SELECT count(*) AS n FROM rating_updates")
        assert cur.fetchone()["n"] == 1
    assert after == before
    assert float(after["home_rating_after"]) == float(first.home_rating_after)


# -- database-level immutability -------------------------------------------


def test_database_refuses_a_direct_update_of_a_processed_fixture(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="already affected ratings"):
        conn.execute("UPDATE fixtures SET home_goals = 9 WHERE provider_fixture_id = 'fd-1'")
    conn.rollback()
    assert _fixture_row(repo)["home_goals"] == 3


def test_database_refuses_changing_the_teams_of_a_processed_fixture(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM teams WHERE canonical_name = 'Coventry City FC'")
        row = cur.fetchone()
    if row is None:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO teams (canonical_name, display_name) "
                "VALUES ('Coventry City FC', 'Coventry City FC') RETURNING id"
            )
            other_id = cur.fetchone()["id"]
        conn.commit()
    else:
        other_id = row["id"]

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE fixtures SET away_team_id = %s WHERE provider_fixture_id = 'fd-1'", (other_id,))
    conn.rollback()
    assert _fixture_row(repo)["away_name"] == "Chelsea FC"


def test_database_refuses_deleting_a_processed_fixture(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)

    with pytest.raises(psycopg.errors.CheckViolation, match="cannot be deleted"):
        conn.execute("DELETE FROM fixtures WHERE provider_fixture_id = 'fd-1'")
    conn.rollback()
    assert _fixture_row(repo) is not None


def test_an_unprocessed_fixture_can_still_be_refreshed(store):
    """A stored-but-never-counted fixture is not history yet."""
    repo, conn = store
    _seed(repo)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO teams (canonical_name, display_name) VALUES ('Arsenal FC', 'Arsenal FC'), "
            "('Chelsea FC', 'Chelsea FC') ON CONFLICT DO NOTHING"
        )
        cur.execute("SELECT id FROM teams WHERE canonical_name = 'Arsenal FC'")
        home_id = cur.fetchone()["id"]
        cur.execute("SELECT id FROM teams WHERE canonical_name = 'Chelsea FC'")
        away_id = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO fixtures (provider_fixture_id, competition, utc_date, status, "
            "  home_team_id, away_team_id) "
            "VALUES ('fd-1', 'PL', %s, 'SCHEDULED', %s, %s)",
            (KICKOFF, home_id, away_id),
        )
    conn.commit()

    outcome = _apply(repo)

    assert outcome.applied is True
    assert _fixture_row(repo)["home_goals"] == 3


# -- review decisions ------------------------------------------------------


def test_acknowledging_a_correction_changes_no_data(store):
    repo, conn = store
    _seed(repo)
    _apply(repo)
    outcome = _apply(repo, home_goals=1)
    before_row = _fixture_row(repo)
    before_ratings = repo.get_ratings()

    assert repo.resolve_correction(outcome.correction_id, "acknowledged", "checked against provider") is True

    assert _fixture_row(repo) == before_row
    assert repo.get_ratings() == before_ratings
    assert repo.list_corrections(status="pending") == []
    resolved = repo.list_corrections(status="acknowledged")
    assert len(resolved) == 1
    assert resolved[0].note == "checked against provider"


def test_a_correction_can_only_be_resolved_once(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    outcome = _apply(repo, home_goals=1)

    assert repo.resolve_correction(outcome.correction_id, "rejected") is True
    assert repo.resolve_correction(outcome.correction_id, "acknowledged") is False


def test_resolve_rejects_an_unknown_status(store):
    repo, _ = store
    _seed(repo)
    _apply(repo)
    outcome = _apply(repo, home_goals=1)
    with pytest.raises(ValidationError):
        repo.resolve_correction(outcome.correction_id, "applied")


# -- 2. baseline cutoff ----------------------------------------------------


def test_import_records_the_snapshots_own_effective_date(store):
    repo, conn = store
    outcome = import_ratings_file(repo, SNAPSHOT)

    assert outcome.baseline_as_of == datetime(2026, 12, 23, 13, 28, 0, tzinfo=timezone.utc)
    with conn.cursor() as cur:
        cur.execute("SELECT baseline_as_of, as_of_source, imported_at FROM rating_imports")
        row = cur.fetchone()
    assert row["baseline_as_of"] == outcome.baseline_as_of
    assert row["as_of_source"] == "sidecar"
    assert row["baseline_as_of"] < row["imported_at"], "the cutoff is not the import time"

    rating_row = repo.get_rating_row("Arsenal FC")
    assert rating_row["baseline_as_of"] == outcome.baseline_as_of
    assert rating_row["as_of_source"] == "sidecar"


def test_an_explicit_as_of_is_recorded_as_an_argument(store):
    repo, _ = store
    explicit = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
    outcome = import_ratings_file(repo, SNAPSHOT, as_of=explicit)
    assert outcome.baseline_as_of == explicit
    assert repo.get_rating_row("Arsenal FC")["as_of_source"] == "argument"


def test_a_file_without_a_declared_date_is_refused(store, tmp_path):
    repo, conn = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")

    with pytest.raises(ImportFileError, match="does not declare its effective date"):
        import_ratings_file(repo, snapshot)

    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM rating_imports")
        assert cur.fetchone()["n"] == 0


def test_a_future_baseline_date_is_refused(store, tmp_path):
    repo, _ = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")
    future = datetime.now(timezone.utc) + timedelta(days=30)
    with pytest.raises(ValidationError, match="in the future"):
        import_ratings_file(repo, snapshot, as_of=future)


def test_a_naive_baseline_date_is_refused(store, tmp_path):
    repo, _ = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")
    with pytest.raises(ImportFileError, match="timezone"):
        import_ratings_file(repo, snapshot, as_of="2026-12-01T00:00:00")


def test_a_malformed_baseline_date_is_refused(store, tmp_path):
    repo, _ = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")
    with pytest.raises(ImportFileError, match="ISO-8601"):
        import_ratings_file(repo, snapshot, as_of="last tuesday")


def test_baseline_cutoff_is_exposed(store):
    repo, _ = store
    assert repo.baseline_cutoff() is None
    _seed(repo)
    cutoff = repo.baseline_cutoff()
    assert cutoff["baseline_as_of"] == BASELINE
    assert cutoff["import_id"] > 0


def test_a_fixture_on_the_cutoff_is_refused(store):
    repo, conn = store
    _seed(repo)
    with pytest.raises(FixtureBeforeBaseline, match="baseline cutoff"):
        _apply(repo, utc_date=BASELINE)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM fixtures")
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT count(*) AS n FROM rating_updates")
        assert cur.fetchone()["n"] == 0
    assert repo.get_ratings() == {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0}


def test_a_fixture_before_the_cutoff_is_refused(store):
    repo, _ = store
    _seed(repo)
    with pytest.raises(FixtureBeforeBaseline):
        _apply(repo, utc_date=BASELINE - timedelta(days=10))


def test_a_fixture_after_the_cutoff_applies(store):
    repo, _ = store
    _seed(repo)
    outcome = _apply(repo, utc_date=BASELINE + timedelta(seconds=1))
    assert outcome.applied is True


def test_unprocessed_fixtures_respect_the_cutoff(store):
    repo, _ = store
    _seed(repo)
    _apply(repo, fixture_id="fd-after", utc_date=KICKOFF)

    pending = repo.unprocessed_fixtures_after_baseline()
    assert pending == [], "the only fixture is already applied"

    with repo.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO fixtures (provider_fixture_id, competition, utc_date, status, "
            "  home_team_id, away_team_id, home_goals, away_goals, result) "
            "SELECT 'fd-later', 'PL', %s, 'FINISHED', home_team_id, away_team_id, 1, 0, 'home_win' "
            "FROM fixtures WHERE provider_fixture_id = 'fd-after'",
            (KICKOFF + timedelta(days=7),),
        )
    repo.conn.commit()

    pending = repo.unprocessed_fixtures_after_baseline()
    assert [row["provider_fixture_id"] for row in pending] == ["fd-later"]
    assert pending[0]["utc_date"] > BASELINE


def test_a_pre_cutoff_fixture_row_is_never_offered_to_the_updater(store):
    """Even if a stale row exists before the cutoff, the updater's query skips it."""
    repo, conn = store
    _seed(repo)
    _apply(repo, fixture_id="fd-seed", utc_date=KICKOFF)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO fixtures (provider_fixture_id, competition, utc_date, status, "
            "  home_team_id, away_team_id, home_goals, away_goals, result) "
            "SELECT 'fd-ancient', 'PL', %s, 'FINISHED', home_team_id, away_team_id, 2, 0, 'home_win' "
            "FROM fixtures WHERE provider_fixture_id = 'fd-seed'",
            (BASELINE - timedelta(days=1),),
        )
    conn.commit()

    pending = repo.unprocessed_fixtures_after_baseline()
    assert "fd-ancient" not in [row["provider_fixture_id"] for row in pending]
