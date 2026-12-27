-- ===========================================================================
-- MIGRATION 002: AUDIT LOG IS APPEND-ONLY
--
-- Makes the database itself refuse to change or delete an audit_logs row.
-- Run it once on EACH database you use (enersync, enersync_test, and Neon).
-- It is safe to run twice. A new database does not need it, because
-- schema.sql already has the same trigger.
-- ===========================================================================

BEGIN;

CREATE OR REPLACE FUNCTION audit_logs_block_changes()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_logs_no_update_delete ON audit_logs;
CREATE TRIGGER audit_logs_no_update_delete
BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_logs_block_changes();

COMMIT;