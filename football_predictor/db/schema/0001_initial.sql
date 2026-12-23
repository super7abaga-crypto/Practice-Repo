-- 0001_initial.sql — MatchLab persistent storage, Phase 1.
--
-- Applied by db/migrate.py inside a single transaction. Never edit an applied
-- migration: add a new numbered file instead (the runner records a checksum and
-- refuses to run if an applied file changed).
--
-- Design notes:
--   * ratings.rating is the live Elo value; ratings.baseline_rating is what the
--     team was seeded with. A team that has never had a result applied keeps
--     rating = baseline_rating and matches_applied = 0, so "initial" and
--     "updated" are distinguishable without a flag that can drift.
--   * rating_imports records where each baseline came from (file, sha256, time),
--     so an imported rating is never an unexplained number.
--   * rating_updates.fixture_id is UNIQUE. That single constraint is what makes
--     "process each completed fixture exactly once" true even if a job runs
--     twice, retries, or two workers race.
--   * No table stores fabricated data. Rows only ever come from the provider
--     payload, the engine, or a recorded import.

CREATE TABLE teams (
    id                BIGSERIAL PRIMARY KEY,
    canonical_name    TEXT        NOT NULL UNIQUE,
    display_name      TEXT        NOT NULL,
    competition       TEXT,
    provider          TEXT        NOT NULL DEFAULT 'football-data.org',
    provider_team_id  TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT teams_canonical_name_not_blank CHECK (length(btrim(canonical_name)) > 0),
    CONSTRAINT teams_display_name_not_blank CHECK (length(btrim(display_name)) > 0)
);

COMMENT ON TABLE teams IS 'One row per club. canonical_name is the identity used by ratings and fixtures.';

CREATE TABLE rating_imports (
    id            BIGSERIAL PRIMARY KEY,
    source_kind   TEXT        NOT NULL,
    source_path   TEXT        NOT NULL,
    source_sha256 TEXT        NOT NULL UNIQUE,
    team_count    INTEGER     NOT NULL CHECK (team_count > 0),
    metadata      JSONB       NOT NULL DEFAULT '{}'::jsonb,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT rating_imports_kind_allowed CHECK (source_kind IN ('snapshot', 'ratings_file', 'manual'))
);

COMMENT ON TABLE rating_imports IS 'Provenance for baseline ratings. source_sha256 is UNIQUE so the same file cannot be imported twice.';

CREATE TABLE ratings (
    team_id            BIGINT PRIMARY KEY REFERENCES teams(id) ON DELETE CASCADE,
    rating             NUMERIC(7,1) NOT NULL,
    baseline_rating    NUMERIC(7,1) NOT NULL,
    baseline_import_id BIGINT REFERENCES rating_imports(id),
    matches_applied    INTEGER     NOT NULL DEFAULT 0,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ratings_value_range CHECK (rating >= 0 AND rating <= 4000),
    CONSTRAINT ratings_baseline_range CHECK (baseline_rating >= 0 AND baseline_rating <= 4000),
    CONSTRAINT ratings_matches_non_negative CHECK (matches_applied >= 0)
);

COMMENT ON COLUMN ratings.baseline_rating IS 'Seed value from rating_imports; never rewritten once a result has been applied.';
COMMENT ON COLUMN ratings.matches_applied IS 'How many fixtures have moved this rating. 0 means the team is still on its baseline.';

CREATE TABLE fixtures (
    id                  BIGSERIAL PRIMARY KEY,
    provider_fixture_id TEXT        NOT NULL UNIQUE,
    competition         TEXT        NOT NULL,
    season              TEXT,
    matchday            INTEGER,
    utc_date            TIMESTAMPTZ NOT NULL,
    status              TEXT        NOT NULL,
    home_team_id        BIGINT      NOT NULL REFERENCES teams(id),
    away_team_id        BIGINT      NOT NULL REFERENCES teams(id),
    home_goals          INTEGER     CHECK (home_goals >= 0),
    away_goals          INTEGER     CHECK (away_goals >= 0),
    result              TEXT        CHECK (result IN ('home_win', 'draw', 'away_win')),
    raw                 JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fixtures_distinct_teams CHECK (home_team_id <> away_team_id),
    CONSTRAINT fixtures_result_needs_score CHECK (
        result IS NULL OR (home_goals IS NOT NULL AND away_goals IS NOT NULL)
    ),
    CONSTRAINT fixtures_result_matches_score CHECK (
        result IS NULL
        OR (result = 'home_win' AND home_goals > away_goals)
        OR (result = 'away_win' AND away_goals > home_goals)
        OR (result = 'draw' AND home_goals = away_goals)
    )
);

COMMENT ON TABLE fixtures IS 'Completed and scheduled fixtures. raw keeps the provider payload for audit.';

CREATE TABLE rating_updates (
    id                 BIGSERIAL PRIMARY KEY,
    fixture_id         BIGINT      NOT NULL UNIQUE REFERENCES fixtures(id) ON DELETE CASCADE,
    home_team_id       BIGINT      NOT NULL REFERENCES teams(id),
    away_team_id       BIGINT      NOT NULL REFERENCES teams(id),
    home_goals         INTEGER     NOT NULL CHECK (home_goals >= 0),
    away_goals         INTEGER     NOT NULL CHECK (away_goals >= 0),
    result             TEXT        NOT NULL CHECK (result IN ('home_win', 'draw', 'away_win')),
    home_rating_before NUMERIC(7,1) NOT NULL,
    home_rating_after  NUMERIC(7,1) NOT NULL,
    away_rating_before NUMERIC(7,1) NOT NULL,
    away_rating_after  NUMERIC(7,1) NOT NULL,
    engine             TEXT        NOT NULL DEFAULT 'elo.update_ratings',
    applied_by         TEXT,
    applied_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE rating_updates IS 'Append-only rating history. fixture_id is UNIQUE: one fixture can move ratings at most once.';

CREATE TABLE fixture_processing (
    fixture_id   BIGINT PRIMARY KEY REFERENCES fixtures(id) ON DELETE CASCADE,
    status       TEXT        NOT NULL,
    attempts     INTEGER     NOT NULL DEFAULT 1,
    last_error   TEXT,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fixture_processing_status_allowed CHECK (status IN ('applied', 'skipped', 'failed')),
    CONSTRAINT fixture_processing_attempts_positive CHECK (attempts > 0),
    CONSTRAINT fixture_processing_error_required CHECK (status <> 'failed' OR last_error IS NOT NULL)
);

COMMENT ON TABLE fixture_processing IS 'Ledger of every fixture the updater looked at, including skipped and failed ones.';

CREATE INDEX fixtures_utc_date_idx ON fixtures (utc_date);
CREATE INDEX fixtures_competition_season_idx ON fixtures (competition, season);
CREATE INDEX rating_updates_applied_at_idx ON rating_updates (applied_at);
CREATE INDEX ratings_matches_applied_idx ON ratings (matches_applied);
