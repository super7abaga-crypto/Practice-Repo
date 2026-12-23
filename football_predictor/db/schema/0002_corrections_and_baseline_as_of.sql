-- 0002_corrections_and_baseline_as_of.sql — review corrections for PR #12.
--
-- Three changes:
--
-- 1. `rating_imports.baseline_as_of` records the date the snapshot is actually
--    effective from, separately from `imported_at`. The two are different facts:
--    a file generated on 23 December can be imported in January, and the updater
--    must replay fixtures after the *snapshot's* cutoff, not after the import.
--    It is nullable only so that rows created before this migration remain
--    readable; the importer now refuses to write a baseline without one.
--
-- 2. `fixture_corrections` is the manual-review queue. When the provider sends a
--    different score, result, kickoff or set of teams for a fixture that has
--    already moved ratings, the difference is recorded here and nothing else
--    changes. Phase 1 deliberately does not reverse ratings.
--
-- 3. Two triggers make "a processed fixture is history" true at the database
--    level, not only in application code: a processed fixture row cannot be
--    updated in any protected column, and cannot be deleted.

ALTER TABLE rating_imports ADD COLUMN baseline_as_of TIMESTAMPTZ;
ALTER TABLE rating_imports ADD COLUMN as_of_source TEXT;

COMMENT ON COLUMN rating_imports.baseline_as_of IS
    'The instant the snapshot is effective from. Fixtures at or before this instant must never be applied again.';
COMMENT ON COLUMN rating_imports.as_of_source IS
    'Where baseline_as_of came from: sidecar (the file states it) or argument (an operator supplied it).';

CREATE TABLE fixture_corrections (
    id             BIGSERIAL PRIMARY KEY,
    fixture_id     BIGINT      NOT NULL REFERENCES fixtures(id) ON DELETE CASCADE,
    detected_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    status         TEXT        NOT NULL DEFAULT 'pending',
    changed_fields TEXT[]      NOT NULL,
    stored         JSONB       NOT NULL,
    incoming       JSONB       NOT NULL,
    fingerprint    TEXT        NOT NULL,
    note           TEXT,
    reviewed_at    TIMESTAMPTZ,
    CONSTRAINT fixture_corrections_status_allowed
        CHECK (status IN ('pending', 'acknowledged', 'rejected')),
    CONSTRAINT fixture_corrections_changed_fields_present
        CHECK (array_length(changed_fields, 1) >= 1),
    CONSTRAINT fixture_corrections_reviewed_has_timestamp
        CHECK (status = 'pending' OR reviewed_at IS NOT NULL),
    CONSTRAINT fixture_corrections_one_pending_per_payload
        UNIQUE (fixture_id, fingerprint)
);

COMMENT ON TABLE fixture_corrections IS
    'Differences reported for a fixture that has already moved ratings. Recorded for manual review; never applied automatically.';

CREATE INDEX fixture_corrections_status_idx ON fixture_corrections (status, detected_at DESC);

-- A processed fixture is immutable in every field that affects a prediction.
CREATE OR REPLACE FUNCTION fixtures_block_processed_changes() RETURNS trigger AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM rating_updates u WHERE u.fixture_id = OLD.id) THEN
        IF (NEW.competition, NEW.season, NEW.matchday, NEW.utc_date, NEW.status,
            NEW.home_team_id, NEW.away_team_id, NEW.home_goals, NEW.away_goals, NEW.result)
           IS DISTINCT FROM
           (OLD.competition, OLD.season, OLD.matchday, OLD.utc_date, OLD.status,
            OLD.home_team_id, OLD.away_team_id, OLD.home_goals, OLD.away_goals, OLD.result)
        THEN
            RAISE EXCEPTION
                'fixture % has already affected ratings; record a correction for manual review instead',
                OLD.provider_fixture_id
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fixtures_immutable_after_processing
    BEFORE UPDATE ON fixtures
    FOR EACH ROW EXECUTE FUNCTION fixtures_block_processed_changes();

-- Deleting a processed fixture would cascade into rating history.
CREATE OR REPLACE FUNCTION fixtures_block_processed_deletes() RETURNS trigger AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM rating_updates u WHERE u.fixture_id = OLD.id) THEN
        RAISE EXCEPTION
            'fixture % has rating history and cannot be deleted',
            OLD.provider_fixture_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fixtures_no_delete_after_processing
    BEFORE DELETE ON fixtures
    FOR EACH ROW EXECUTE FUNCTION fixtures_block_processed_deletes();
