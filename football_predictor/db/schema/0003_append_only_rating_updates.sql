-- rating_updates is the audit trail: it explains every rating movement. It is
-- append-only at the database level, not just by convention, so no future script,
-- manual fix-up or "quick correction" can rewrite what happened.
--
-- Corrections are recorded in fixture_corrections and reviewed by a human; this
-- phase deliberately provides no path that reverses or recalculates a rating.

CREATE FUNCTION rating_updates_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'rating_updates is append-only: TRUNCATE is not permitted'
            USING ERRCODE = 'check_violation';
    END IF;
    RAISE EXCEPTION
        'rating_updates is append-only: % is not permitted on fixture %',
        TG_OP, OLD.fixture_id
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER rating_updates_no_update
    BEFORE UPDATE ON rating_updates
    FOR EACH ROW EXECUTE FUNCTION rating_updates_append_only();

CREATE TRIGGER rating_updates_no_delete
    BEFORE DELETE ON rating_updates
    FOR EACH ROW EXECUTE FUNCTION rating_updates_append_only();

CREATE TRIGGER rating_updates_no_truncate
    BEFORE TRUNCATE ON rating_updates
    FOR EACH STATEMENT EXECUTE FUNCTION rating_updates_append_only();
