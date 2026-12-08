-- The login user keeps running migrations by SET ROLE solob_migrator (see the gateway migrate command).
-- solob_migrator owns the tables. FORCE makes that owner subject to the policies too.
-- solob_app and solob_worker can use every table; organisation isolation is the policy, not a missing grant.
-- app.staff is '1' for this policy and 'on' for the launch policies. Both mean a platform operator.

DO $$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r'
  LOOP
    EXECUTE format('ALTER TABLE public.%I OWNER TO solob_migrator', r.relname);
  END LOOP;
END $$;

ALTER TABLE workflow_runs FORCE ROW LEVEL SECURITY;
ALTER TABLE business_projects FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS workflow_org ON workflow_runs;
CREATE POLICY workflow_org ON workflow_runs
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  );

DROP POLICY IF EXISTS project_org ON business_projects;
CREATE POLICY project_org ON business_projects
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR organization_id = current_setting('app.org_id', true)
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR organization_id = current_setting('app.org_id', true)
  );

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO solob_app, solob_worker;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO solob_readonly;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO solob_app, solob_worker, solob_migrator;

ALTER DEFAULT PRIVILEGES FOR ROLE solob_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO solob_app, solob_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE solob_migrator IN SCHEMA public
  GRANT SELECT ON TABLES TO solob_readonly;
