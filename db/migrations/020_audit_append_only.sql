-- Audit and step history are append-only. A later migration may add columns.
-- It must not rewrite or delete a row. Execution roles lose UPDATE and DELETE.
-- The trigger also stops the table owner, including a cascade or a user delete.

ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS before_state JSONB;
ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS after_state JSONB;

ALTER TABLE step_runs ADD COLUMN IF NOT EXISTS before_state JSONB;
ALTER TABLE step_runs ADD COLUMN IF NOT EXISTS after_state JSONB;

ALTER TABLE flow_amount_revisions
  ADD COLUMN IF NOT EXISTS change_kind TEXT NOT NULL DEFAULT 'modify';

ALTER TABLE flow_amount_revisions DROP CONSTRAINT IF EXISTS flow_amount_revisions_change_kind_check;
ALTER TABLE flow_amount_revisions
  ADD CONSTRAINT flow_amount_revisions_change_kind_check
  CHECK (change_kind IN ('set', 'modify'));

CREATE OR REPLACE FUNCTION solob_reject_append_only()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'Ajout seul : cette ligne ne peut pas être modifiée ni supprimée.'
    USING ERRCODE = '42501';
END;
$$;

DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events;
CREATE TRIGGER audit_events_append_only
  BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW
  EXECUTE FUNCTION solob_reject_append_only();

DROP TRIGGER IF EXISTS audit_events_no_truncate ON audit_events;
CREATE TRIGGER audit_events_no_truncate
  BEFORE TRUNCATE ON audit_events
  FOR EACH STATEMENT
  EXECUTE FUNCTION solob_reject_append_only();

DROP TRIGGER IF EXISTS step_runs_append_only ON step_runs;
CREATE TRIGGER step_runs_append_only
  BEFORE UPDATE OR DELETE ON step_runs
  FOR EACH ROW
  EXECUTE FUNCTION solob_reject_append_only();

DROP TRIGGER IF EXISTS step_runs_no_truncate ON step_runs;
CREATE TRIGGER step_runs_no_truncate
  BEFORE TRUNCATE ON step_runs
  FOR EACH STATEMENT
  EXECUTE FUNCTION solob_reject_append_only();

DO $$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT DISTINCT table_name, grantee
    FROM information_schema.role_table_grants
    WHERE table_schema = 'public'
      AND table_name IN ('audit_events', 'step_runs')
      AND privilege_type IN ('UPDATE', 'DELETE', 'TRUNCATE')
      AND grantee NOT IN ('solob_migrator', 'PUBLIC')
  LOOP
    EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.%I FROM %I', r.table_name, r.grantee);
  END LOOP;
END $$;

REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_events FROM solob_app, solob_worker, solob_readonly, PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE step_runs FROM solob_app, solob_worker, solob_readonly, PUBLIC;
GRANT SELECT, INSERT ON TABLE audit_events TO solob_app, solob_worker;
GRANT SELECT, INSERT ON TABLE step_runs TO solob_app, solob_worker;
GRANT SELECT ON TABLE audit_events TO solob_readonly;
GRANT SELECT ON TABLE step_runs TO solob_readonly;

DO $$
DECLARE cname text;
BEGIN
  SELECT con.conname INTO cname
  FROM pg_constraint con
  JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
  WHERE con.conrelid = 'audit_events'::regclass
    AND con.contype = 'f'
    AND att.attname = 'actor_user_id';
  IF cname IS NOT NULL THEN
    EXECUTE format('ALTER TABLE audit_events DROP CONSTRAINT %I', cname);
  END IF;
END $$;

ALTER TABLE audit_events
  ADD CONSTRAINT audit_events_actor_user_id_fkey
  FOREIGN KEY (actor_user_id) REFERENCES users (id) ON DELETE RESTRICT;

DO $$
DECLARE cname text;
BEGIN
  SELECT con.conname INTO cname
  FROM pg_constraint con
  JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
  WHERE con.conrelid = 'step_runs'::regclass
    AND con.contype = 'f'
    AND att.attname = 'instance_id';
  IF cname IS NOT NULL THEN
    EXECUTE format('ALTER TABLE step_runs DROP CONSTRAINT %I', cname);
  END IF;
END $$;

ALTER TABLE step_runs
  ADD CONSTRAINT step_runs_instance_id_fkey
  FOREIGN KEY (instance_id) REFERENCES workflow_runs (id) ON DELETE RESTRICT;
