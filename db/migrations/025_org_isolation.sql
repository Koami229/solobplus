-- Organisation isolation and separation of duties. Additive.
-- A NULL org_id is a platform dossier: visible to the worker and to solob_app
-- when no organisation is selected. It is hidden from every organisation session.
-- No price, role, client or key is inserted.
--
-- Rollback (not applied by migrate; covered by the flow test, then rolled back):
--   DROP TRIGGER IF EXISTS human_tasks_separation ON human_tasks;
--   DROP FUNCTION IF EXISTS solob_separation_of_duties();
--   DROP FUNCTION IF EXISTS solob_copy_org();
--   ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_opener_not_first;
--   ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_distinct_second;
--   DROP the policies named below, then DROP FUNCTION solob_queue_visible(text);
--   DROP FUNCTION solob_org_visible(text, text); DROP FUNCTION solob_run_visible(text, text);

ALTER TABLE human_tasks ADD COLUMN IF NOT EXISTS requester_id TEXT;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'step_runs', 'step_jobs', 'human_tasks', 'timers', 'outbox',
    'finance_documents', 'finance_invoices', 'finance_statement_lines', 'finance_reconciliations',
    'finance_anomalies', 'finance_payments', 'finance_payout_batches',
    'support_tickets', 'purchase_requests', 'purchase_orders',
    'flow_amounts', 'flow_proposals', 'staffing_checklist_items',
    'crm_accounts', 'crm_contacts', 'crm_opportunities', 'crm_activities'
  ]
  LOOP
    EXECUTE format('ALTER TABLE %I ADD COLUMN IF NOT EXISTS org_id TEXT', t);
  END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS idx_workflow_runs_org ON workflow_runs (org_id);
CREATE INDEX IF NOT EXISTS idx_step_jobs_org ON step_jobs (org_id);

ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_opener_not_first;
ALTER TABLE finance_payout_batches ADD CONSTRAINT payout_opener_not_first
  CHECK (first_approver IS NULL OR first_approver <> opened_by);
ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_distinct_second;
ALTER TABLE finance_payout_batches ADD CONSTRAINT payout_distinct_second
  CHECK (
    second_approver IS NULL
    OR (second_approver <> opened_by AND (first_approver IS NULL OR second_approver <> first_approver))
  );

CREATE OR REPLACE FUNCTION solob_org_visible(row_org TEXT) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT
    current_setting('app.staff', true) IN ('1', 'on')
    OR (row_org IS NOT NULL AND row_org = current_setting('app.org_id', true))
    OR (
      row_org IS NULL
      AND coalesce(current_setting('app.org_id', true), '') = ''
      AND current_user IN ('solob_app', 'solob_worker')
    );
$$;

CREATE OR REPLACE FUNCTION solob_run_visible(row_org TEXT, run_id TEXT) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT solob_org_visible(row_org)
    OR (
      coalesce(current_setting('app.org_id', true), '') <> ''
      AND run_id IS NOT NULL
      AND EXISTS (
        SELECT 1 FROM workflow_runs r
        WHERE r.id = run_id AND r.org_id = current_setting('app.org_id', true)
      )
    );
$$;

CREATE OR REPLACE FUNCTION solob_queue_visible(row_org TEXT, run_id TEXT) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT solob_run_visible(row_org, run_id) OR current_setting('app.queue', true) = '1';
$$;

CREATE OR REPLACE FUNCTION solob_copy_org() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.org_id IS NULL AND NEW.instance_id IS NOT NULL THEN
    SELECT org_id INTO NEW.org_id FROM workflow_runs WHERE id = NEW.instance_id;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION solob_separation_of_duties() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE approver_role TEXT;
BEGIN
  IF NEW.status IS NULL OR NEW.status NOT IN ('approved', 'rejected') THEN
    RETURN NEW;
  END IF;
  IF NEW.requester_id IS NOT NULL AND NEW.decided_by IS NOT NULL AND NEW.decided_by = NEW.requester_id THEN
    RAISE EXCEPTION 'SELF_APPROVAL_FORBIDDEN' USING ERRCODE = '42501';
  END IF;
  IF NEW.step IN ('finance_amount', 'finance_review', 'first_approval', 'second_approval') THEN
    SELECT role INTO approver_role FROM users WHERE id = NEW.decided_by AND is_active;
    IF approver_role IS DISTINCT FROM 'finance' THEN
      RAISE EXCEPTION 'FINANCE_ROLE_REQUIRED' USING ERRCODE = '42501';
    END IF;
  END IF;
  IF NEW.step = 'second_approval' AND NEW.decided_by IS NOT NULL AND EXISTS (
    SELECT 1 FROM human_tasks h
    WHERE h.instance_id = NEW.instance_id AND h.step = 'first_approval'
      AND h.decided_by = NEW.decided_by AND h.id IS DISTINCT FROM NEW.id
  ) THEN
    RAISE EXCEPTION 'DISTINCT_APPROVER' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS human_tasks_separation ON human_tasks;
CREATE TRIGGER human_tasks_separation
  BEFORE INSERT OR UPDATE ON human_tasks
  FOR EACH ROW EXECUTE FUNCTION solob_separation_of_duties();

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['step_runs', 'step_jobs', 'human_tasks', 'timers', 'flow_amounts', 'flow_proposals', 'staffing_checklist_items', 'finance_invoices', 'finance_anomalies', 'finance_payout_batches', 'purchase_orders']
  LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_copy_org', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION solob_copy_org()', t || '_copy_org', t);
  END LOOP;
END $$;

DROP POLICY IF EXISTS project_org ON business_projects;
CREATE POLICY project_org ON business_projects
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR organization_id = current_setting('app.org_id', true)
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR (organization_id IS NOT NULL AND organization_id = current_setting('app.org_id', true))
  );

DROP POLICY IF EXISTS workflow_org ON workflow_runs;
CREATE POLICY workflow_org ON workflow_runs
  USING (solob_org_visible(org_id) OR current_user = 'solob_worker')
  WITH CHECK (solob_org_visible(org_id));

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'step_runs', 'human_tasks', 'flow_amounts', 'flow_proposals', 'staffing_checklist_items',
    'finance_documents', 'finance_invoices', 'finance_statement_lines', 'finance_reconciliations',
    'finance_anomalies', 'finance_payments', 'finance_payout_batches',
    'support_tickets', 'purchase_requests', 'purchase_orders'
  ]
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS org_isolation ON %I', t);
    IF t IN ('step_runs', 'human_tasks', 'flow_amounts', 'flow_proposals', 'staffing_checklist_items', 'finance_invoices', 'finance_anomalies', 'finance_payout_batches', 'purchase_orders') THEN
      EXECUTE format('CREATE POLICY org_isolation ON %I USING (solob_run_visible(org_id, instance_id)) WITH CHECK (solob_run_visible(org_id, instance_id))', t);
    ELSE
      EXECUTE format('CREATE POLICY org_isolation ON %I USING (solob_org_visible(org_id)) WITH CHECK (solob_org_visible(org_id))', t);
    END IF;
  END LOOP;
END $$;

ALTER TABLE step_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE step_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON step_jobs;
CREATE POLICY org_isolation ON step_jobs
  USING (solob_queue_visible(org_id, instance_id))
  WITH CHECK (solob_queue_visible(org_id, instance_id));

ALTER TABLE timers ENABLE ROW LEVEL SECURITY;
ALTER TABLE timers FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON timers;
CREATE POLICY org_isolation ON timers
  USING (solob_queue_visible(org_id, instance_id))
  WITH CHECK (solob_queue_visible(org_id, instance_id));

ALTER TABLE outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON outbox;
CREATE POLICY org_isolation ON outbox
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  );

ALTER TABLE crm_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE crm_accounts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON crm_accounts;
CREATE POLICY org_isolation ON crm_accounts
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR (org_id IS NOT NULL AND org_id = current_setting('app.org_id', true))
  );

ALTER TABLE crm_opportunities ENABLE ROW LEVEL SECURITY;
ALTER TABLE crm_opportunities FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON crm_opportunities;
CREATE POLICY org_isolation ON crm_opportunities
  USING (solob_run_visible(org_id, instance_id) OR current_user = 'solob_worker')
  WITH CHECK (solob_run_visible(org_id, instance_id) OR current_user = 'solob_worker');

ALTER TABLE crm_contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE crm_contacts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON crm_contacts;
CREATE POLICY org_isolation ON crm_contacts
  USING (EXISTS (SELECT 1 FROM crm_accounts a WHERE a.id = crm_contacts.account_id) OR current_user = 'solob_worker')
  WITH CHECK (EXISTS (SELECT 1 FROM crm_accounts a WHERE a.id = crm_contacts.account_id) OR current_user = 'solob_worker');

ALTER TABLE crm_activities ENABLE ROW LEVEL SECURITY;
ALTER TABLE crm_activities FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS org_isolation ON crm_activities;
CREATE POLICY org_isolation ON crm_activities
  USING (EXISTS (SELECT 1 FROM crm_opportunities o WHERE o.id = crm_activities.opportunity_id) OR current_user = 'solob_worker')
  WITH CHECK (EXISTS (SELECT 1 FROM crm_opportunities o WHERE o.id = crm_activities.opportunity_id) OR current_user = 'solob_worker');

GRANT EXECUTE ON FUNCTION solob_org_visible(TEXT) TO solob_app, solob_worker, solob_migrator;
GRANT EXECUTE ON FUNCTION solob_run_visible(TEXT, TEXT) TO solob_app, solob_worker, solob_migrator;
GRANT EXECUTE ON FUNCTION solob_queue_visible(TEXT, TEXT) TO solob_app, solob_worker, solob_migrator;
GRANT EXECUTE ON FUNCTION solob_copy_org() TO solob_app, solob_worker, solob_migrator;
GRANT EXECUTE ON FUNCTION solob_separation_of_duties() TO solob_app, solob_worker, solob_migrator;
