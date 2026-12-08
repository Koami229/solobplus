-- Organisation RLS and distinct database roles.
-- The table owner (migrations) bypasses RLS. solob_app and solob_worker do not.
-- app.staff = 1 is the platform operator. app.org_id is one organisation.

-- Roles are cluster-wide. The lock is its own statement so the next statement
-- sees a fresh snapshot. The handler covers the snapshot that was taken before the wait.
SELECT pg_advisory_lock(872361);
DO $$
BEGIN
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'solob_migrator') THEN CREATE ROLE solob_migrator NOLOGIN; END IF;
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'solob_worker') THEN CREATE ROLE solob_worker NOLOGIN; END IF;
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'solob_readonly') THEN CREATE ROLE solob_readonly NOLOGIN; END IF;
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'solob_app') THEN CREATE ROLE solob_app NOLOGIN; END IF;
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
END $$;
SELECT pg_advisory_unlock(872361);

GRANT solob_migrator TO CURRENT_USER;
GRANT solob_app TO CURRENT_USER;
GRANT solob_worker TO CURRENT_USER;
GRANT solob_readonly TO CURRENT_USER;

ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS org_id TEXT;

GRANT USAGE ON SCHEMA public TO solob_app, solob_worker, solob_readonly, solob_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON workflow_runs, step_runs, step_jobs, human_tasks, timers, outbox, business_projects
  TO solob_app, solob_worker, solob_migrator;
GRANT SELECT ON workflow_runs, step_runs, step_jobs, human_tasks, timers, outbox, business_projects
  TO solob_readonly;

ALTER TABLE workflow_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE business_projects ENABLE ROW LEVEL SECURITY;

CREATE POLICY workflow_org ON workflow_runs
  USING (
    current_setting('app.staff', true) = '1'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  )
  WITH CHECK (
    current_setting('app.staff', true) = '1'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  );

CREATE POLICY project_org ON business_projects
  USING (
    current_setting('app.staff', true) = '1'
    OR organization_id = current_setting('app.org_id', true)
  )
  WITH CHECK (
    current_setting('app.staff', true) = '1'
    OR organization_id = current_setting('app.org_id', true)
  );
