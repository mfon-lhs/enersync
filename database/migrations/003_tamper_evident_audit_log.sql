-- ===========================================================================
-- MIGRATION 003: TAMPER-EVIDENT AUDIT LOG
--
-- Gives every audit_logs row a fingerprint (row_hash) worked out from its own
-- contents AND the previous row's fingerprint. Change or remove an old row and
-- every fingerprint after it stops matching. verify_audit_chain() re-checks them.
--
-- Run migration 002 first. Run this once on EACH database you use (enersync,
-- enersync_test and Neon). It is safe to run twice. A new database does not
-- need it, because schema.sql already has the same parts (all except PART 5).
-- ===========================================================================

BEGIN;

-- Stop with a clear message if migration 002 has not been run
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'audit_logs_no_update_delete') THEN
        RAISE EXCEPTION 'Run migration 002 first (database/migrations/002_audit_log_append_only.sql)';
    END IF;
END
$$;

-- PART 1. Three new columns
ALTER TABLE audit_logs
    ADD COLUMN IF NOT EXISTS chain_seq BIGINT,
    ADD COLUMN IF NOT EXISTS prev_hash TEXT,
    ADD COLUMN IF NOT EXISTS row_hash  TEXT;

-- PART 2. The fingerprint recipe. It turns a row, plus the previous fingerprint, into 64 letters and digits.
CREATE OR REPLACE FUNCTION audit_row_hash(
    p_prev TEXT, p_chain_seq BIGINT, p_log_id BIGINT, p_user_id INT, p_action_type TEXT,
    p_table_name TEXT, p_record_id INT, p_old_value JSONB, p_new_value JSONB,
    p_ip_address TEXT, p_created_at TIMESTAMPTZ
) RETURNS TEXT AS $$
    SELECT encode(sha256(convert_to(
        jsonb_build_array(
            p_prev, p_chain_seq, p_log_id, p_user_id, p_action_type, p_table_name, p_record_id,
            p_old_value, p_new_value, p_ip_address,
            to_char(p_created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US')
        )::text, 'UTF8')), 'hex');
$$ LANGUAGE sql;

-- PART 3. The check. It walks the chain in order and reports how many rows it
-- looked at and the first row that does not fit (NULL when everything fits).
CREATE OR REPLACE FUNCTION verify_audit_chain(OUT entries_checked BIGINT, OUT first_broken_log_id BIGINT)
AS $$
    WITH ordered AS (
        SELECT a.*,
               lag(a.row_hash)  OVER w AS expected_prev,
               lag(a.chain_seq) OVER w AS seq_before
        FROM audit_logs a
        WINDOW w AS (ORDER BY a.chain_seq)
    ), checked AS (
        SELECT log_id, chain_seq,
               COALESCE(
                   row_hash IS NULL
                   OR chain_seq IS NULL
                   OR prev_hash IS DISTINCT FROM expected_prev
                   OR chain_seq <> COALESCE(seq_before, 0) + 1
                   OR row_hash <> audit_row_hash(prev_hash, chain_seq, log_id, user_id, action_type,
                                                 table_name, record_id, old_value, new_value,
                                                 ip_address, created_at),
                   TRUE) AS broken
        FROM ordered
    )
    SELECT count(*), (array_agg(log_id ORDER BY chain_seq) FILTER (WHERE broken))[1]
    FROM checked;
$$ LANGUAGE sql;

-- PART 4. Seal every NEW audit row as it is added
CREATE OR REPLACE FUNCTION audit_logs_chain()
RETURNS TRIGGER AS $$
DECLARE
    last_seq  BIGINT;
    last_hash TEXT;
BEGIN
    -- One audit row is sealed at a time, so two changes at the same moment cannot link to the same previous row
    PERFORM pg_advisory_xact_lock(7710443);
    SELECT chain_seq, row_hash INTO last_seq, last_hash
    FROM audit_logs WHERE chain_seq IS NOT NULL ORDER BY chain_seq DESC LIMIT 1;

    NEW.chain_seq := COALESCE(last_seq, 0) + 1;
    NEW.prev_hash := last_hash;
    NEW.row_hash := audit_row_hash(NEW.prev_hash, NEW.chain_seq, NEW.log_id, NEW.user_id, NEW.action_type,
                                   NEW.table_name, NEW.record_id, NEW.old_value, NEW.new_value,
                                   NEW.ip_address, NEW.created_at);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_logs_chain_insert ON audit_logs;
CREATE TRIGGER audit_logs_chain_insert
BEFORE INSERT ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_logs_chain();

-- PART 5 (migration only). Seal the rows that already exist, oldest first.
-- This has to change old rows, so the append-only trigger is switched off for a moment.
ALTER TABLE audit_logs DISABLE TRIGGER audit_logs_no_update_delete;

DO $$
DECLARE
    r    RECORD;
    seq  BIGINT;
    prev TEXT;
    h    TEXT;
BEGIN
    SELECT COALESCE(max(chain_seq), 0) INTO seq FROM audit_logs;
    SELECT row_hash INTO prev FROM audit_logs WHERE chain_seq = seq;
    FOR r IN SELECT * FROM audit_logs WHERE row_hash IS NULL ORDER BY log_id LOOP
        seq := seq + 1;
        h := audit_row_hash(prev, seq, r.log_id, r.user_id, r.action_type, r.table_name, r.record_id,
                            r.old_value, r.new_value, r.ip_address, r.created_at);
        UPDATE audit_logs SET chain_seq = seq, prev_hash = prev, row_hash = h WHERE log_id = r.log_id;
        prev := h;
    END LOOP;
END
$$;

ALTER TABLE audit_logs ENABLE TRIGGER audit_logs_no_update_delete;

-- PART 6. Now every row has a fingerprint, so require one
ALTER TABLE audit_logs
    ALTER COLUMN chain_seq SET NOT NULL,
    ALTER COLUMN row_hash  SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_logs_chain_seq ON audit_logs (chain_seq);

COMMIT;