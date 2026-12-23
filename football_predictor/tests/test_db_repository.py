"""Repository tests: exactly-once application, rollback, and honest failures."""

from datetime import datetime, timezone

import pytest

pytest.importorskip("psycopg")

from db import repository as repo_module
from db.connection import DatabaseUnavailable, connect
from db.repository import RatingsRepository
from db.validation import ValidationError
from db_support import requires_postgres, temporary_schema

pytestmark = requires_postgres

KICKOFF = datetime(2026, 8, 21, 19, 0, tzinfo=timezone.utc)
BASELINE = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)


def _seed(repo: RatingsRepository, ratings=None):
    ratings = ratings or {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0}
    return repo.import_baseline(
        ratings,
        source_kind="snapshot",
        source_path="tests/fixture.json",
        source_sha256="a" * 64,
        baseline_as_of=BASELINE,
        as_of_source="argument",
    )


def _apply(repo: RatingsRepository, fixture_id="fd-1", result="home_win", home_goals=3, away_goals=0):
    return repo.apply_fixture_result(
        provider_fixture_id=fixture_id,
        competition="PL",
        season="2026",
        matchday=1,
        utc_date=KICKOFF,
        home_team="Arsenal FC",
        away_team="Chelsea FC",
        home_goals=home_goals,
        away_goals=away_goals,
        result=result,
        raw={"id": fixture_id},
        applied_by="pytest",
    )


def test_import_baseline_inserts_ratings(store):
    repo, _ = store
    outcome = _seed(repo)
    assert outcome.created is True
    assert outcome.inserted == 2
    assert repo.get_ratings() == {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0}


def test_rating_row_distinguishes_baseline_from_updated(store):
    repo, _ = store
    _seed(repo)
    before = repo.get_rating_row("Arsenal FC")
    assert before["is_baseline"] is True
    assert before["matches_applied"] == 0
    assert before["baseline_rating"] == before["rating"] == 1600.0

    _apply(repo)

    after = repo.get_rating_row("Arsenal FC")
    assert after["is_baseline"] is False
    assert after["matches_applied"] == 1
    assert after["baseline_rating"] == 1600.0, "baseline must not move"
    assert after["rating"] != 1600.0, "current rating must move"
    assert after["baseline_import_id"] == before["baseline_import_id"]


def test_fixture_cannot_update_ratings_twice(store):
    repo, conn = store
    _seed(repo)
    first = _apply(repo)
    assert first.applied is True

    ratings_after_first = repo.get_ratings()
    second = _apply(repo)

    assert second.applied is False
    assert second.reason == "already_applied"
    assert repo.get_ratings() == ratings_after_first, "ratings must not move again"
    assert len(repo.get_history()) == 1
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM rating_updates")
        assert cur.fetchone()["n"] == 1


def test_a_second_worker_that_already_claimed_the_fixture_is_a_no_op(store):
    """Simulates a racing worker: another session claimed the fixture first.

    History is append-only, so the claim is simulated by writing the
    `fixture_processing` row directly, which is exactly what the racing worker
    would have committed before this attempt began.
    """
    repo, conn = store
    _seed(repo)

    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO teams (canonical_name, display_name) VALUES ('Arsenal FC', 'Arsenal FC') "
            "ON CONFLICT (canonical_name) DO NOTHING"
        )
        cur.execute(
            "INSERT INTO fixtures (provider_fixture_id, competition, utc_date, status, "
            "  home_team_id, away_team_id) "
            "SELECT 'fd-1', 'PL', %s, 'FINISHED', h.id, a.id FROM teams h, teams a "
            "WHERE h.canonical_name = 'Arsenal FC' AND a.canonical_name = 'Chelsea FC'",
            (KICKOFF,),
        )
        cur.execute(
            "INSERT INTO fixture_processing (fixture_id, status) "
            "SELECT id, 'applied' FROM fixtures WHERE provider_fixture_id = 'fd-1'"
        )

    before = repo.get_ratings()
    outcome = _apply(repo)
    assert outcome.applied is False
    assert outcome.reason == "already_applied"
    assert repo.get_ratings() == before


def test_rating_history_records_before_and_after(store):
    repo, _ = store
    _seed(repo)
    outcome = _apply(repo)

    history = repo.get_history("Arsenal FC")
    assert len(history) == 1
    row = history[0]
    assert row["provider_fixture_id"] == "fd-1"
    assert (row["home_goals"], row["away_goals"], row["result"]) == (3, 0, "home_win")
    assert row["home_rating_before"] == outcome.home_rating_before == 1600.0
    assert row["home_rating_after"] == outcome.home_rating_after
    assert row["away_rating_before"] == outcome.away_rating_before == 1490.0
    assert row["away_rating_after"] == outcome.away_rating_after


def test_ratings_maths_matches_the_engine(store):
    from elo import update_ratings

    repo, _ = store
    _seed(repo)
    outcome = _apply(repo, result="draw", home_goals=1, away_goals=1)
    expected_home, expected_away = update_ratings(1600.0, 1490.0, "draw")
    assert outcome.home_rating_after == expected_home
    assert outcome.away_rating_after == expected_away


def test_two_fixtures_both_apply(store):
    repo, _ = store
    _seed(repo)
    _apply(repo, fixture_id="fd-1")
    _apply(repo, fixture_id="fd-2", result="away_win", home_goals=0, away_goals=1)
    assert repo.get_rating_row("Arsenal FC")["matches_applied"] == 2
    assert repo.processed_fixture_ids() == {"fd-1", "fd-2"}


def test_a_failure_mid_apply_leaves_nothing_half_done_and_can_be_retried(store, monkeypatch):
    """Interrupted job: rollback, then a clean retry succeeds."""
    repo, conn = store
    _seed(repo)
    baseline = repo.get_ratings()

    def boom(*args, **kwargs):
        raise RuntimeError("process killed mid-update")

    monkeypatch.setattr(repo_module, "update_ratings", boom)
    with pytest.raises(RuntimeError):
        _apply(repo)

    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM rating_updates")
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT count(*) AS n FROM fixture_processing")
        assert cur.fetchone()["n"] == 0
    assert repo.get_ratings() == baseline
    assert repo.processed_fixture_ids() == set()

    monkeypatch.undo()
    retried = _apply(repo)
    assert retried.applied is True
    assert repo.processed_fixture_ids() == {"fd-1"}


def test_contradictory_score_is_rejected_and_writes_nothing(store):
    repo, conn = store
    _seed(repo)
    with pytest.raises(ValidationError):
        _apply(repo, result="draw", home_goals=3, away_goals=0)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM fixtures")
        assert cur.fetchone()["n"] == 0
    assert repo.get_ratings() == {"Arsenal FC": 1600.0, "Chelsea FC": 1490.0}


def test_a_team_cannot_play_itself(store):
    repo, _ = store
    _seed(repo)
    with pytest.raises(ValidationError, match="cannot play itself"):
        repo.apply_fixture_result(
            provider_fixture_id="fd-self",
            competition="PL",
            utc_date=KICKOFF,
            home_team="Arsenal FC",
            away_team="Arsenal FC",
            home_goals=1,
            away_goals=0,
            result="home_win",
        )


def test_naive_datetime_is_rejected(store):
    repo, _ = store
    _seed(repo)
    with pytest.raises(ValidationError, match="timezone-aware"):
        repo.apply_fixture_result(
            provider_fixture_id="fd-naive",
            competition="PL",
            utc_date=datetime(2026, 8, 21, 19, 0),
            home_team="Arsenal FC",
            away_team="Chelsea FC",
            home_goals=1,
            away_goals=0,
            result="home_win",
        )


def test_unknown_team_reads_the_engine_default(store):
    repo, _ = store
    _seed(repo)
    assert repo.get_rating("Nowhere United") == 1500.0
    assert repo.is_rated("Nowhere United") is False
    assert repo.is_rated("Arsenal FC") is True


def test_newly_seen_team_gets_a_default_row_when_it_plays(store):
    repo, _ = store
    _seed(repo)
    repo.apply_fixture_result(
        provider_fixture_id="fd-promoted",
        competition="PL",
        utc_date=KICKOFF,
        home_team="Arsenal FC",
        away_team="Coventry City FC",
        home_goals=2,
        away_goals=1,
        result="home_win",
    )
    row = repo.get_rating_row("Coventry City FC")
    assert row is not None
    assert row["baseline_rating"] == 1500.0
    assert row["baseline_import_id"] is None, "a default has no import provenance"


def test_history_limit_is_validated(store):
    repo, _ = store
    with pytest.raises(ValidationError):
        repo.get_history(limit=0)


# -- failure behaviour -----------------------------------------------------


def test_unreachable_database_raises_instead_of_defaulting():
    with pytest.raises(DatabaseUnavailable):
        connect("postgresql://postgres@127.0.0.1:1/postgres", )


def test_repository_on_a_dead_connection_raises_instead_of_defaulting(store):
    repo, _ = store
    _seed(repo)
    repo.conn.close()
    with pytest.raises(DatabaseUnavailable):
        repo.get_ratings()
    with pytest.raises(DatabaseUnavailable):
        repo.get_rating("Arsenal FC")


def test_health_reports_disconnected_after_close(store):
    repo, _ = store
    repo.conn.close()
    report = repo.health()
    assert report.connected is False
    assert "unreachable" in report.summary()


def test_health_distinguishes_unmigrated_from_unreachable():
    """A fresh database is reachable; saying 'unreachable' would be a lie."""
    from db.repository import RatingsRepository
    from db_support import temporary_schema

    with temporary_schema() as (conn, _):
        report = RatingsRepository(conn).health(pending=("0001_initial",))
        assert report.connected is True
        assert report.migrated is False
        assert "not migrated" in report.summary()


def test_missing_database_url_is_a_configuration_error(monkeypatch):
    from db.connection import DatabaseNotConfigured, database_url

    monkeypatch.delenv("MATCHLAB_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(DatabaseNotConfigured):
        database_url()


def test_a_write_is_durable_even_after_a_read_in_the_same_session():
    """Regression: a read opens an implicit transaction; the write must still commit.

    Before the fix, `with conn.transaction()` inside that implicit transaction was
    only a SAVEPOINT, so closing the session discarded the fixture, the history row
    and the rating change while every in-session assertion still passed.
    """
    from datetime import datetime, timezone

    import psycopg
    from psycopg.rows import dict_row

    from db import migrate as migrations
    from db.repository import RatingsRepository
    from db_support import temporary_schema, test_dsn

    with temporary_schema() as (conn, schema):
        migrations.migrate(conn)
        repo = RatingsRepository(conn)
        _seed(repo)

        repo.get_ratings()  # opens an implicit transaction
        outcome = repo.apply_fixture_result(
            provider_fixture_id="fd-durable",
            competition="PL",
            utc_date=datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc),
            home_team="Arsenal FC",
            away_team="Chelsea FC",
            home_goals=2,
            away_goals=0,
            result="home_win",
        )
        assert outcome.applied is True
        repo.close()  # close without an explicit commit, as a real script does

        fresh = psycopg.connect(test_dsn(), row_factory=dict_row)
        try:
            fresh.execute(f'SET search_path TO "{schema}"')
            with fresh.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM fixtures")
                assert cur.fetchone()["n"] == 1
                cur.execute("SELECT count(*) AS n FROM rating_updates")
                assert cur.fetchone()["n"] == 1
                cur.execute(
                    "SELECT r.matches_applied FROM ratings r JOIN teams t ON t.id = r.team_id "
                    "WHERE t.canonical_name = 'Arsenal FC'"
                )
                assert cur.fetchone()["matches_applied"] == 1
        finally:
            fresh.close()
