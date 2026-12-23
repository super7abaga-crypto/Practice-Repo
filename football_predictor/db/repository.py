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

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import psycopg

from elo import update_ratings
from storage import DEFAULT_RATING

from db import validation
from db.connection import DatabaseUnavailable, connect


@dataclass(frozen=True)
class ImportOutcome:
    """What one baseline import did."""

    import_id: int
    created: bool
    inserted: int
    refreshed: int
    preserved: int
    team_count: int

    def summary(self) -> str:
        return (
            f"import {self.import_id}: {self.inserted} inserted, "
            f"{self.refreshed} refreshed, {self.preserved} preserved, "
            f"{self.team_count} teams"
        )


@dataclass(frozen=True)
class ApplyOutcome:
    """What one fixture application did."""

    applied: bool
    fixture_id: int
    reason: str
    home_rating_before: float | None = None
    home_rating_after: float | None = None
    away_rating_before: float | None = None
    away_rating_after: float | None = None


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


class RatingsRepository:
    """Storage for teams, ratings, fixtures and rating history."""

    def __init__(self, conn: psycopg.Connection):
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
                    "       i.source_kind, i.source_path, i.source_sha256, i.imported_at "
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
        metadata: dict[str, Any] | None = None,
    ) -> ImportOutcome:
        """Seed baseline ratings, preserving anything already updated.

        Re-importing the same file (same sha256) is a no-op. A team whose rating
        has already been moved by a result is never overwritten: it is counted as
        `preserved` and left exactly as it was.
        """
        if source_kind not in ("snapshot", "ratings_file", "manual"):
            raise validation.ValidationError(
                f"source_kind must be snapshot, ratings_file or manual, got {source_kind!r}"
            )
        cleaned = validation.validate_ratings(ratings)

        try:
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cur.execute(
                        "SELECT id, team_count FROM rating_imports WHERE source_sha256 = %s",
                        (source_sha256,),
                    )
                    existing = cur.fetchone()
                    if existing:
                        return ImportOutcome(
                            import_id=int(existing["id"]),
                            created=False,
                            inserted=0,
                            refreshed=0,
                            preserved=0,
                            team_count=int(existing["team_count"]),
                        )

                    cur.execute(
                        "INSERT INTO rating_imports "
                        "(source_kind, source_path, source_sha256, team_count, metadata) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (
                            source_kind,
                            source_path,
                            source_sha256,
                            len(cleaned),
                            psycopg.types.json.Jsonb(metadata or {}),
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

        Returns `applied=False, reason="already_applied"` when the fixture was
        processed before, so a retried or duplicated job is harmless.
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
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    team_ids = self._ensure_teams(cur, (home, away))

                    cur.execute(
                        "INSERT INTO fixtures (provider_fixture_id, competition, season, "
                        "  matchday, utc_date, status, home_team_id, away_team_id, "
                        "  home_goals, away_goals, result, raw, updated_at) "
                        "VALUES (%s, %s, %s, %s, %s, 'FINISHED', %s, %s, %s, %s, %s, %s, now()) "
                        "ON CONFLICT (provider_fixture_id) DO UPDATE SET "
                        "  competition = EXCLUDED.competition, season = EXCLUDED.season, "
                        "  matchday = EXCLUDED.matchday, utc_date = EXCLUDED.utc_date, "
                        "  status = EXCLUDED.status, home_goals = EXCLUDED.home_goals, "
                        "  away_goals = EXCLUDED.away_goals, result = EXCLUDED.result, "
                        "  raw = EXCLUDED.raw, updated_at = now() "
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

                    # Claim the fixture. This is the exactly-once gate.
                    cur.execute(
                        "INSERT INTO fixture_processing (fixture_id, status, attempts) "
                        "VALUES (%s, 'applied', 1) "
                        "ON CONFLICT (fixture_id) DO NOTHING RETURNING fixture_id",
                        (fixture_id,),
                    )
                    if cur.fetchone() is None:
                        return ApplyOutcome(
                            applied=False,
                            fixture_id=fixture_id,
                            reason="already_applied",
                        )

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
                        home_rating_before=float(home_before),
                        home_rating_after=float(home_after),
                        away_rating_before=float(away_before),
                        away_rating_after=float(away_after),
                    )
        except psycopg.Error as exc:
            raise DatabaseUnavailable(f"Applying fixture {fixture_key} failed: {exc}") from exc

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
