"""db.repository — the only code that reads or writes MatchLab's tables.

The engine stays where it is: this module imports `elo.update_ratings()` and
`storage.DEFAULT_RATING` and does not reimplement any maths. Its job is to make
storage *safe*: every write is validated, transactional and idempotent.

Two guarantees worth stating plainly, because the rest of the system depends on
them:

**A fixture moves ratings at most once.** `rating_updates.fixture_id` is UNIQUE,
and the updater claims the fixture in `fixture_processing` before touching a
rating. A retried job, a double schedule or two racing workers all end up with
the second attempt reporting `already_applied` instead of doubling the change.

**A failure leaves nothing half-done.** The claim, the rating history row and the
rating update share one transaction. If the process dies mid-way, Postgres rolls
all of it back and the fixture is simply unprocessed, so the next run retries it.

**A database problem is an error, never a default.** Methods raise
`DatabaseUnavailable`; nothing here quietly returns 1500-rated teams, because a
prediction built on invented ratings is worse than a visible failure.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.pq import TransactionStatus

from elo import update_ratings
from storage import DEFAULT_RATING

from db import validation
from db.connection import ConnectionNotOwned, DatabaseUnavailable, connect


@dataclass(frozen=True)
class ImportOutcome:
    """What one baseline import did."""

    import_id: int
    created: bool
    inserted: int
    refreshed: int
    preserved: int
    team_count: int
    baseline_as_of: datetime | None = None

    def summary(self) -> str:
        return (
            f"import {self.import_id}: {self.inserted} inserted, "
            f"{self.refreshed} refreshed, {self.preserved} preserved, "
            f"{self.team_count} teams"
        )


@dataclass(frozen=True)
class ApplyOutcome:
    """What one fixture application did.

    `reason` is one of:
      applied            ratings moved
      already_applied    an `applied` claim already exists, so nothing moved
      correction_pending the provider sent different data for a fixture that has
                         already moved ratings; recorded for manual review and
                         deliberately NOT applied

    `retried` is True when this application took over a `failed` or `skipped`
    claim, meaning an earlier attempt did not count the fixture.
    """

    applied: bool
    fixture_id: int
    reason: str
    retried: bool = False
    home_rating_before: float | None = None
    home_rating_after: float | None = None
    away_rating_before: float | None = None
    away_rating_after: float | None = None
    correction_id: int | None = None
    changed_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class CorrectionRecord:
    """One queued difference for a fixture that already moved ratings."""

    id: int
    fixture_id: int
    provider_fixture_id: str
    status: str
    changed_fields: tuple[str, ...]
    detected_at: datetime
    note: str | None = None
    created: bool = True


@dataclass(frozen=True)
class HealthReport:
    connected: bool
    pending_migrations: tuple[str, ...]
    teams: int
    fixtures: int
    rating_updates: int
    migrated: bool = True

    def summary(self) -> str:
        if not self.connected:
            return "database: unreachable"
        if not self.migrated:
            return "database: reachable, schema not migrated yet"
        return (
            f"database: ok | teams {self.teams} | fixtures {self.fixtures} | "
            f"rating updates {self.rating_updates} | pending migrations "
            f"{len(self.pending_migrations)}"
        )


#: Columns that feed a prediction. Once a fixture has moved ratings these are
#: frozen; a difference is queued for review instead of being written.
PROTECTED_FIXTURE_FIELDS = (
    "competition",
    "season",
    "matchday",
    "utc_date",
    "status",
    "home_team_id",
    "away_team_id",
    "home_goals",
    "away_goals",
    "result",
)


def diff_fixture(stored: dict[str, Any], incoming: dict[str, Any]) -> tuple[str, ...]:
    """Which protected fields differ between the stored row and the provider.

    Only fields that feed a prediction are compared. `raw` and `updated_at` are
    allowed to change on a re-fetch: a provider adding a field to its payload is
    not a correction.
    """
    changed = []
    for field in PROTECTED_FIXTURE_FIELDS:
        if stored.get(field) != incoming.get(field):
            changed.append(field)
    return tuple(changed)


class FixtureBeforeBaseline(validation.ValidationError):
    """The fixture is on or before the baseline cutoff and must not be replayed."""


class RatingsRepository:
    """Storage for teams, ratings, fixtures and rating history."""

    def __init__(self, conn: psycopg.Connection):
        """Bind the repository to a connection it may treat as its own.

        Connection-ownership policy (review finding 1):

        * The repository owns the connection. It never commits work it did not
          start, and it refuses a connection it cannot safely own.
        * The connection must be in autocommit mode. That is what stops a plain
          read from leaving an implicit transaction open, so a later
          `with conn.transaction()` is a real transaction and not a savepoint
          that a `close()` would silently discard.
        * At the start of every public write the connection must be idle. If a
          caller has an uncommitted transaction in flight, the write is refused
          with `ConnectionNotOwned` instead of committing the caller's work.
        * Callers who need several writes to be atomic should not try to wrap
          the repository; the repository is the unit of atomicity by design.

        Use `db.connection.connect()` (autocommit) or `RatingsRepository.from_env()`.
        """
        if conn.closed:
            raise DatabaseUnavailable("Cannot use a closed connection")
        if not conn.autocommit:
            raise ConnectionNotOwned(
                "RatingsRepository needs an autocommit connection so it can own its "
                "transactions; use db.connection.connect() or from_env(). Opening with "
                "autocommit off lets a read leave an implicit transaction that a later "
                "close() would discard."
            )
        self.conn = conn

    # -- construction -----------------------------------------------------

    @classmethod
    def from_env(cls) -> "RatingsRepository":
        return cls(connect())

    def close(self) -> None:
        try:
            self.conn.close()
        except psycopg.Error:
            pass

    def _require_clean(self) -> None:
        """Refuse to write while someone else's transaction is open on this connection.

        This replaces the earlier `conn.commit()`. Committing an ambient
        transaction would publish a caller's unfinished work as a side effect of
        a rating write, so the repository raises instead. With autocommit on, a
        previous read leaves the connection idle, which is what keeps a
        read-then-write sequence durable without borrowing anyone's transaction.
        """
        if self.conn.closed:
            raise DatabaseUnavailable("The database connection is closed")
        status = self.conn.info.transaction_status
        if status != TransactionStatus.IDLE:
            raise ConnectionNotOwned(
                "This connection has a transaction already in progress that the "
                "repository did not start. Commit or roll it back first; the "
                "repository will not commit another caller's work for them."
            )

    def __enter__(self) -> "RatingsRepository":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- reads ------------------------------------------------------------

    def get_ratings(self) -> dict[str, float]:
        """Every stored rating as {team: rating}, the same shape storage.py uses."""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT t.canonical_name, r.rating "
                    "FROM ratings r JOIN teams t ON t.id = r.team_id "
                    "ORDER BY t.canonical_name"
                )
                rows = cur.fetchall()
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read ratings: {exc}") from exc
        return {row["canonical_name"]: float(row["rating"]) for row in rows}

    def get_rating(self, team: str) -> float:
        """One team's rating, or DEFAULT_RATING when the team is unknown.

        Matches the engine's own rule (`get_rating` in storage.py) so the two
        storage backends cannot disagree. A database failure raises instead.
        """
        name = validation.clean_team_name(team)
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT r.rating FROM ratings r JOIN teams t ON t.id = r.team_id "
                    "WHERE t.canonical_name = %s",
                    (name,),
                )
                row = cur.fetchone()
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read rating for {name}: {exc}") from exc
        return float(row["rating"]) if row else float(DEFAULT_RATING)

    def is_rated(self, team: str) -> bool:
        """True when a rating row exists (i.e. not merely the 1500 default)."""
        name = validation.clean_team_name(team)
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM ratings r JOIN teams t ON t.id = r.team_id "
                    "WHERE t.canonical_name = %s",
                    (name,),
                )
                return cur.fetchone() is not None
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not check rating for {name}: {exc}") from exc

    def get_rating_row(self, team: str) -> dict[str, Any] | None:
        """Baseline, current value and provenance for one team."""
        name = validation.clean_team_name(team)
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT t.canonical_name, r.rating, r.baseline_rating, "
                    "       r.matches_applied, r.baseline_import_id, "
                    "       i.source_kind, i.source_path, i.source_sha256, i.imported_at, "
                    "       i.baseline_as_of, i.as_of_source "
                    "FROM ratings r "
                    "JOIN teams t ON t.id = r.team_id "
                    "LEFT JOIN rating_imports i ON i.id = r.baseline_import_id "
                    "WHERE t.canonical_name = %s",
                    (name,),
                )
                row = cur.fetchone()
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read rating row for {name}: {exc}") from exc
        if not row:
            return None
        row = dict(row)
        row["rating"] = float(row["rating"])
        row["baseline_rating"] = float(row["baseline_rating"])
        row["is_baseline"] = row["matches_applied"] == 0
        return row

    def get_history(self, team: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Rating updates, newest first, optionally for one team."""
        if limit < 1 or limit > 5000:
            raise validation.ValidationError("limit must be between 1 and 5000")
        params: list[Any] = []
        where = ""
        if team:
            name = validation.clean_team_name(team)
            where = "WHERE ht.canonical_name = %s OR at.canonical_name = %s"
            params.extend([name, name])
        params.append(limit)
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT u.id, f.provider_fixture_id, f.competition, f.utc_date, "
                    "       ht.canonical_name AS home_team, at.canonical_name AS away_team, "
                    "       u.home_goals, u.away_goals, u.result, "
                    "       u.home_rating_before, u.home_rating_after, "
                    "       u.away_rating_before, u.away_rating_after, u.applied_at "
                    "FROM rating_updates u "
                    "JOIN fixtures f ON f.id = u.fixture_id "
                    "JOIN teams ht ON ht.id = u.home_team_id "
                    "JOIN teams at ON at.id = u.away_team_id "
                    f"{where} ORDER BY u.applied_at DESC, u.id DESC LIMIT %s",
                    params,
                )
                rows = cur.fetchall()
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read rating history: {exc}") from exc
        history = []
        for row in rows:
            item = dict(row)
            for key in (
                "home_rating_before",
                "home_rating_after",
                "away_rating_before",
                "away_rating_after",
            ):
                item[key] = float(item[key])
            history.append(item)
        return history

    def processed_fixture_ids(self) -> set[str]:
        """Provider ids already applied. The updater's skip list."""
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT f.provider_fixture_id FROM fixture_processing p "
                    "JOIN fixtures f ON f.id = p.fixture_id "
                    "WHERE p.status = 'applied'"
                )
                return {row["provider_fixture_id"] for row in cur.fetchall()}
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read processed fixtures: {exc}") from exc

    def health(self, pending: tuple[str, ...] = ()) -> HealthReport:
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT (SELECT count(*) FROM teams) AS teams, "
                    "(SELECT count(*) FROM fixtures) AS fixtures, "
                    "(SELECT count(*) FROM rating_updates) AS rating_updates"
                )
                row = cur.fetchone()
        except psycopg.errors.UndefinedTable:
            # Reachable, but nothing has been migrated. Not the same as an outage.
            return HealthReport(True, pending, 0, 0, 0, migrated=False)
        except psycopg.Error:
            return HealthReport(False, pending, 0, 0, 0)
        return HealthReport(
            connected=True,
            pending_migrations=pending,
            teams=int(row["teams"]),
            fixtures=int(row["fixtures"]),
            rating_updates=int(row["rating_updates"]),
        )

    # -- writes -----------------------------------------------------------

    def import_baseline(
        self,
        ratings: dict[str, Any],
        *,
        source_kind: str,
        source_path: str,
        source_sha256: str,
        baseline_as_of: datetime,
        as_of_source: str = "argument",
        metadata: dict[str, Any] | None = None,
    ) -> ImportOutcome:
        """Seed baseline ratings, preserving anything already updated.

        `baseline_as_of` is the instant the snapshot is effective from, which is
        not the import time: a file generated in December can be imported in
        January. It is required, because a baseline without a cutoff cannot tell
        the updater which fixtures have already been counted.

        Re-importing the same file (same sha256) is a no-op. A team whose rating
        has already been moved by a result is never overwritten: it is counted as
        `preserved` and left exactly as it was.
        """
        if source_kind not in ("snapshot", "ratings_file", "manual"):
            raise validation.ValidationError(
                f"source_kind must be snapshot, ratings_file or manual, got {source_kind!r}"
            )
        if as_of_source not in ("sidecar", "argument"):
            raise validation.ValidationError(
                f"as_of_source must be sidecar or argument, got {as_of_source!r}"
            )
        if not isinstance(baseline_as_of, datetime):
            raise validation.ValidationError(
                "baseline_as_of is required and must be a datetime "
                f"(got {type(baseline_as_of).__name__})"
            )
        if baseline_as_of.tzinfo is None:
            raise validation.ValidationError("baseline_as_of must be timezone-aware")
        if baseline_as_of > utc_now():
            raise validation.ValidationError(
                f"baseline_as_of {baseline_as_of.isoformat()} is in the future"
            )
        cleaned = validation.validate_ratings(ratings)

        try:
            self._require_clean()
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cur.execute(
                        "SELECT id, team_count FROM rating_imports WHERE source_sha256 = %s",
                        (source_sha256,),
                    )
                    existing = cur.fetchone()
                    if existing:
                        cur.execute(
                            "SELECT baseline_as_of FROM rating_imports WHERE id = %s",
                            (existing["id"],),
                        )
                        existing_as_of = cur.fetchone()["baseline_as_of"]
                        return ImportOutcome(
                            import_id=int(existing["id"]),
                            created=False,
                            inserted=0,
                            refreshed=0,
                            preserved=0,
                            team_count=int(existing["team_count"]),
                            baseline_as_of=existing_as_of,
                        )

                    cur.execute(
                        "INSERT INTO rating_imports "
                        "(source_kind, source_path, source_sha256, team_count, metadata, "
                        " baseline_as_of, as_of_source) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (
                            source_kind,
                            source_path,
                            source_sha256,
                            len(cleaned),
                            psycopg.types.json.Jsonb(metadata or {}),
                            baseline_as_of,
                            as_of_source,
                        ),
                    )
                    import_id = int(cur.fetchone()["id"])

                    team_ids = self._ensure_teams(cur, cleaned.keys())

                    cur.execute(
                        "SELECT team_id, matches_applied FROM ratings "
                        "WHERE team_id = ANY(%s) FOR UPDATE",
                        (list(team_ids.values()),),
                    )
                    state = {
                        int(row["team_id"]): int(row["matches_applied"])
                        for row in cur.fetchall()
                    }

                    inserted = refreshed = preserved = 0
                    for team, rating in cleaned.items():
                        team_id = team_ids[team]
                        matches = state.get(team_id)
                        if matches is None:
                            cur.execute(
                                "INSERT INTO ratings "
                                "(team_id, rating, baseline_rating, baseline_import_id, "
                                " matches_applied, updated_at) "
                                "VALUES (%s, %s, %s, %s, 0, now())",
                                (team_id, rating, rating, import_id),
                            )
                            inserted += 1
                        elif matches == 0:
                            cur.execute(
                                "UPDATE ratings SET rating = %s, baseline_rating = %s, "
                                "baseline_import_id = %s, updated_at = now() "
                                "WHERE team_id = %s",
                                (rating, rating, import_id, team_id),
                            )
                            refreshed += 1
                        else:
                            preserved += 1

                    return ImportOutcome(
                        import_id=import_id,
                        created=True,
                        inserted=inserted,
                        refreshed=refreshed,
                        preserved=preserved,
                        team_count=len(cleaned),
                        baseline_as_of=baseline_as_of,
                    )
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Baseline import failed: {exc}") from exc

    def apply_fixture_result(
        self,
        *,
        provider_fixture_id: str,
        competition: str,
        utc_date: datetime,
        home_team: str,
        away_team: str,
        home_goals: int,
        away_goals: int,
        result: str,
        season: str | None = None,
        matchday: int | None = None,
        raw: dict[str, Any] | None = None,
        applied_by: str | None = None,
    ) -> ApplyOutcome:
        """Apply one finished fixture to both ratings, exactly once.

        Three outcomes, and only one of them writes a rating:

        * `applied` — the fixture is new (or was stored but never counted), so the
          ratings move and a history row is written.
        * `already_applied` — an identical re-fetch. Nothing changes.
        * `correction_pending` — the provider sent a different score, result,
          kickoff or set of teams for a fixture that has already moved ratings.
          The stored fixture and the ratings are left exactly as they were and the
          difference is queued in `fixture_corrections` for a human. Phase 1 never
          reverses a rating automatically.

        A fixture on or before the baseline cutoff is refused outright: it is
        already inside the imported ratings, so applying it would count it twice.
        """
        fixture_key = validation.validate_fixture_id(provider_fixture_id)
        home = validation.clean_team_name(home_team)
        away = validation.clean_team_name(away_team)
        if home == away:
            raise validation.ValidationError(f"A team cannot play itself: {home!r}")
        if not isinstance(utc_date, datetime):
            raise validation.ValidationError(
                f"utc_date must be a datetime, got {type(utc_date).__name__}"
            )
        if utc_date.tzinfo is None:
            raise validation.ValidationError("utc_date must be timezone-aware")
        home_goals, away_goals, result = validation.validate_score_and_result(
            home_goals, away_goals, result
        )

        try:
            self._require_clean()
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cutoff = self._baseline_cutoff(cur)
                    if cutoff and utc_date <= cutoff["baseline_as_of"]:
                        raise FixtureBeforeBaseline(
                            f"fixture {fixture_key} kicked off {utc_date.isoformat()}, on or "
                            f"before the baseline cutoff {cutoff['baseline_as_of'].isoformat()} "
                            f"(import {cutoff['import_id']}); its result is already reflected in "
                            "the baseline ratings"
                        )

                    team_ids = self._ensure_teams(cur, (home, away))
                    incoming = {
                        "competition": competition,
                        "season": season,
                        "matchday": matchday,
                        "utc_date": utc_date,
                        "status": "FINISHED",
                        "home_team_id": team_ids[home],
                        "away_team_id": team_ids[away],
                        "home_goals": home_goals,
                        "away_goals": away_goals,
                        "result": result,
                    }

                    cur.execute(
                        "SELECT f.id, f.provider_fixture_id, f.competition, f.season, f.matchday, "
                        "       f.utc_date, f.status, f.home_team_id, f.away_team_id, "
                        "       f.home_goals, f.away_goals, f.result, "
                        "       EXISTS (SELECT 1 FROM rating_updates u WHERE u.fixture_id = f.id) "
                        "         AS processed "
                        "FROM fixtures f WHERE f.provider_fixture_id = %s FOR UPDATE",
                        (fixture_key,),
                    )
                    existing = cur.fetchone()

                    if existing and existing["processed"]:
                        changed = diff_fixture(existing, incoming)
                        if not changed:
                            return ApplyOutcome(
                                applied=False,
                                fixture_id=int(existing["id"]),
                                reason="already_applied",
                            )
                        correction = self._queue_correction(cur, existing, incoming, changed)
                        return ApplyOutcome(
                            applied=False,
                            fixture_id=int(existing["id"]),
                            reason="correction_pending",
                            correction_id=correction.id,
                            changed_fields=correction.changed_fields,
                        )

                    if existing:
                        # Stored but never counted (for example a scheduled fixture
                        # that has now been played), so refreshing it is safe.
                        fixture_id = int(existing["id"])
                        cur.execute(
                            "UPDATE fixtures SET competition = %s, season = %s, matchday = %s, "
                            "  utc_date = %s, status = 'FINISHED', home_team_id = %s, "
                            "  away_team_id = %s, home_goals = %s, away_goals = %s, result = %s, "
                            "  raw = %s, updated_at = now() WHERE id = %s",
                            (
                                competition,
                                season,
                                matchday,
                                utc_date,
                                team_ids[home],
                                team_ids[away],
                                home_goals,
                                away_goals,
                                result,
                                psycopg.types.json.Jsonb(raw or {}),
                                fixture_id,
                            ),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO fixtures (provider_fixture_id, competition, season, "
                            "  matchday, utc_date, status, home_team_id, away_team_id, "
                            "  home_goals, away_goals, result, raw, updated_at) "
                            "VALUES (%s, %s, %s, %s, %s, 'FINISHED', %s, %s, %s, %s, %s, %s, now()) "
                            "RETURNING id",
                            (
                                fixture_key,
                                competition,
                                season,
                                matchday,
                                utc_date,
                                team_ids[home],
                                team_ids[away],
                                home_goals,
                                away_goals,
                                result,
                                psycopg.types.json.Jsonb(raw or {}),
                            ),
                        )
                        fixture_id = int(cur.fetchone()["id"])

                    retried = False

                    # Claim the fixture. This is the exactly-once gate.
                    #
                    # Only an `applied` claim means the result has already moved the
                    # ratings. A `failed` or `skipped` claim means an earlier attempt
                    # did not count this fixture, so the retry takes the claim over
                    # instead of being turned away as a duplicate.
                    #
                    # The guard is in the UPDATE's WHERE clause rather than in
                    # Python: the conflicting row is locked by this statement, so two
                    # concurrent retries serialise here and only one of them gets a
                    # row back. The loser blocks until the winner commits, re-reads
                    # the row as `applied`, and returns no row.
                    cur.execute(
                        "INSERT INTO fixture_processing "
                        "  (fixture_id, status, attempts, last_error, processed_at) "
                        "VALUES (%s, 'applied', 1, NULL, now()) "
                        "ON CONFLICT (fixture_id) DO UPDATE "
                        "  SET status = 'applied', "
                        "      attempts = fixture_processing.attempts + 1, "
                        "      last_error = NULL, "
                        "      processed_at = now() "
                        "  WHERE fixture_processing.status <> 'applied' "
                        "RETURNING attempts",
                        (fixture_id,),
                    )
                    claim = cur.fetchone()
                    if claim is None:
                        return ApplyOutcome(
                            applied=False,
                            fixture_id=fixture_id,
                            reason="already_applied",
                        )
                    if int(claim["attempts"]) > 1:
                        retried = True

                    # A club seen for the first time starts on the engine default,
                    # recorded as a row with no import provenance so it is visibly
                    # a default rather than an imported rating.
                    for team_id in (team_ids[home], team_ids[away]):
                        cur.execute(
                            "INSERT INTO ratings "
                            "(team_id, rating, baseline_rating, baseline_import_id, matches_applied) "
                            "VALUES (%s, %s, %s, NULL, 0) ON CONFLICT (team_id) DO NOTHING",
                            (team_id, DEFAULT_RATING, DEFAULT_RATING),
                        )

                    cur.execute(
                        "SELECT team_id, rating FROM ratings WHERE team_id = ANY(%s) "
                        "ORDER BY team_id FOR UPDATE",
                        ([team_ids[home], team_ids[away]],),
                    )
                    current = {
                        int(row["team_id"]): Decimal(row["rating"])
                        for row in cur.fetchall()
                    }

                    home_before = current[team_ids[home]]
                    away_before = current[team_ids[away]]
                    new_home, new_away = update_ratings(
                        float(home_before), float(away_before), result
                    )
                    home_after = validation.normalise_rating(new_home, home)
                    away_after = validation.normalise_rating(new_away, away)

                    cur.execute(
                        "INSERT INTO rating_updates (fixture_id, home_team_id, away_team_id, "
                        "  home_goals, away_goals, result, home_rating_before, home_rating_after, "
                        "  away_rating_before, away_rating_after, applied_by) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            fixture_id,
                            team_ids[home],
                            team_ids[away],
                            home_goals,
                            away_goals,
                            result,
                            home_before,
                            home_after,
                            away_before,
                            away_after,
                            applied_by,
                        ),
                    )
                    cur.execute(
                        "UPDATE ratings SET rating = %s, matches_applied = matches_applied + 1, "
                        "updated_at = now() WHERE team_id = %s",
                        (home_after, team_ids[home]),
                    )
                    cur.execute(
                        "UPDATE ratings SET rating = %s, matches_applied = matches_applied + 1, "
                        "updated_at = now() WHERE team_id = %s",
                        (away_after, team_ids[away]),
                    )

                    return ApplyOutcome(
                        applied=True,
                        fixture_id=fixture_id,
                        reason="applied",
                        retried=retried,
                        home_rating_before=float(home_before),
                        home_rating_after=float(home_after),
                        away_rating_before=float(away_before),
                        away_rating_after=float(away_after),
                    )
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Applying fixture {fixture_key} failed: {exc}") from exc

    # -- baseline cutoff ---------------------------------------------------

    def _baseline_cutoff(self, cur: psycopg.Cursor) -> dict[str, Any] | None:
        cur.execute(
            "SELECT id, baseline_as_of, source_path, source_kind FROM rating_imports "
            "WHERE baseline_as_of IS NOT NULL "
            "ORDER BY baseline_as_of DESC, id DESC LIMIT 1"
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "import_id": int(row["id"]),
            "baseline_as_of": row["baseline_as_of"],
            "source_path": row["source_path"],
            "source_kind": row["source_kind"],
        }

    def baseline_cutoff(self) -> dict[str, Any] | None:
        """The effective date of the newest baseline import, or None.

        Phase 2 must only apply fixtures with `utc_date` strictly after this
        instant. Returns None only when no baseline has been imported at all.
        """
        try:
            with self.conn.cursor() as cur:
                return self._baseline_cutoff(cur)
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not read the baseline cutoff: {exc}") from exc

    def unprocessed_fixtures_after_baseline(self, limit: int = 500) -> list[dict[str, Any]]:
        """Stored, finished fixtures after the cutoff that have not been applied.

        This is the query the Phase 2 updater will run. It deliberately does not
        include fixtures on or before the cutoff, because their results are
        already inside the baseline ratings.
        """
        if limit < 1 or limit > 10000:
            raise validation.ValidationError("limit must be between 1 and 10000")
        try:
            with self.conn.cursor() as cur:
                cutoff = self._baseline_cutoff(cur)
                as_of = cutoff["baseline_as_of"] if cutoff else None
                cur.execute(
                    "SELECT f.id, f.provider_fixture_id, f.competition, f.season, f.matchday, "
                    "       f.utc_date, f.home_goals, f.away_goals, f.result, "
                    "       ht.canonical_name AS home_team, at.canonical_name AS away_team "
                    "FROM fixtures f "
                    "JOIN teams ht ON ht.id = f.home_team_id "
                    "JOIN teams at ON at.id = f.away_team_id "
                    "LEFT JOIN fixture_processing p "
                    "  ON p.fixture_id = f.id AND p.status = 'applied' "
                    "WHERE f.result IS NOT NULL AND p.fixture_id IS NULL "
                    "  AND (%s::timestamptz IS NULL OR f.utc_date > %s::timestamptz) "
                    "ORDER BY f.utc_date LIMIT %s",
                    (as_of, as_of, limit),
                )
                return [dict(row) for row in cur.fetchall()]
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not list unprocessed fixtures: {exc}") from exc

    # -- corrections -------------------------------------------------------

    def _queue_correction(
        self,
        cur: psycopg.Cursor,
        stored: dict[str, Any],
        incoming: dict[str, Any],
        changed: tuple[str, ...],
    ) -> CorrectionRecord:
        """Record a difference for review. Never touches fixtures or ratings."""
        stored_snapshot = {
            field: (stored[field].isoformat() if isinstance(stored[field], datetime) else stored[field])
            for field in PROTECTED_FIXTURE_FIELDS
        }
        incoming_snapshot = {
            field: (
                incoming[field].isoformat()
                if isinstance(incoming[field], datetime)
                else incoming[field]
            )
            for field in PROTECTED_FIXTURE_FIELDS
        }
        fingerprint = hashlib.sha256(
            json.dumps(incoming_snapshot, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

        cur.execute(
            "INSERT INTO fixture_corrections "
            "(fixture_id, changed_fields, stored, incoming, fingerprint) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (fixture_id, fingerprint) DO NOTHING "
            "RETURNING id, detected_at, status",
            (
                int(stored["id"]),
                list(changed),
                psycopg.types.json.Jsonb(stored_snapshot),
                psycopg.types.json.Jsonb(incoming_snapshot),
                fingerprint,
            ),
        )
        row = cur.fetchone()
        created = row is not None
        if not created:
            # Same payload reported again: return the row already queued.
            cur.execute(
                "SELECT id, detected_at, status FROM fixture_corrections "
                "WHERE fixture_id = %s AND fingerprint = %s",
                (int(stored["id"]), fingerprint),
            )
            row = cur.fetchone()
        return CorrectionRecord(
            id=int(row["id"]),
            fixture_id=int(stored["id"]),
            provider_fixture_id=str(stored["provider_fixture_id"]),
            status=str(row["status"]),
            changed_fields=changed,
            detected_at=row["detected_at"],
            created=created,
        )

    def list_corrections(self, status: str | None = "pending", limit: int = 100) -> list[CorrectionRecord]:
        """Queued corrections, newest first. Defaults to the pending ones."""
        if status is not None and status not in ("pending", "acknowledged", "rejected"):
            raise validation.ValidationError(
                f"status must be pending, acknowledged, rejected or None, got {status!r}"
            )
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT c.id, c.fixture_id, f.provider_fixture_id, c.status, "
                    "       c.changed_fields, c.detected_at, c.note "
                    "FROM fixture_corrections c "
                    "JOIN fixtures f ON f.id = c.fixture_id "
                    "WHERE (%s::text IS NULL OR c.status = %s::text) "
                    "ORDER BY c.detected_at DESC, c.id DESC LIMIT %s",
                    (status, status, limit),
                )
                return [
                    CorrectionRecord(
                        id=int(row["id"]),
                        fixture_id=int(row["fixture_id"]),
                        provider_fixture_id=row["provider_fixture_id"],
                        status=row["status"],
                        changed_fields=tuple(row["changed_fields"]),
                        detected_at=row["detected_at"],
                        note=row["note"],
                    )
                    for row in cur.fetchall()
                ]
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not list corrections: {exc}") from exc

    def resolve_correction(self, correction_id: int, status: str, note: str | None = None) -> bool:
        """Mark a correction acknowledged or rejected.

        This records the review decision only. It does not change the fixture, the
        ratings or the history: applying a correction needs a designed reversal
        path, which Phase 1 deliberately does not have.
        """
        if status not in ("acknowledged", "rejected"):
            raise validation.ValidationError(
                f"status must be acknowledged or rejected, got {status!r}"
            )
        try:
            self._require_clean()
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cur.execute(
                        "UPDATE fixture_corrections SET status = %s, note = %s, "
                        "reviewed_at = now() WHERE id = %s AND status = 'pending' "
                        "RETURNING id",
                        (status, note, correction_id),
                    )
                    return cur.fetchone() is not None
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Could not resolve correction {correction_id}: {exc}") from exc

    def _ensure_teams(self, cur: psycopg.Cursor, names) -> dict[str, int]:
        """Insert any missing teams and return {name: team_id}."""
        wanted = sorted({validation.clean_team_name(name) for name in names})
        for name in wanted:
            cur.execute(
                "INSERT INTO teams (canonical_name, display_name) VALUES (%s, %s) "
                "ON CONFLICT (canonical_name) DO NOTHING",
                (name, name),
            )
        cur.execute(
            "SELECT id, canonical_name FROM teams WHERE canonical_name = ANY(%s)",
            (wanted,),
        )
        found = {row["canonical_name"]: int(row["id"]) for row in cur.fetchall()}
        missing = [name for name in wanted if name not in found]
        if missing:
            raise validation.ValidationError(f"Could not resolve teams: {missing}")
        return found


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
