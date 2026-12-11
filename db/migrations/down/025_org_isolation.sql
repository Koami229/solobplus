-- Reverse 025_org_isolation.sql. Not applied by the forward migrator.
-- workflow_runs.org_id stays: migration 016 added it.
-- The policies from 018 are put back on workflow_runs and business_projects.

DROP TRIGGER IF EXISTS human_tasks_separation ON human_tasks;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'step_runs', 'step_jobs', 'human_tasks', 'timers', 'flow_amounts', 'flow_proposals',
    'staffing_checklist_items', 'finance_invoices', 'finance_anomalies', 'finance_payout_batches',
    'purchase_orders'
  ]
  LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_copy_org', t);
  END LOOP;
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'step_runs', 'step_jobs', 'human_tasks', 'timers', 'outbox',
    'flow_amounts', 'flow_proposals', 'staffing_checklist_items',
    'finance_documents', 'finance_invoices', 'finance_statement_lines', 'finance_reconciliations',
    'finance_anomalies', 'finance_payments', 'finance_payout_batches',
    'support_tickets', 'purchase_requests', 'purchase_orders',
    'crm_accounts', 'crm_contacts', 'crm_opportunities', 'crm_activities'
  ]
  LOOP
    EXECUTE format('DROP POLICY IF EXISTS org_isolation ON %I', t);
    EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I DISABLE ROW LEVEL SECURITY', t);
  END LOOP;
END $$;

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

ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_opener_not_first;
ALTER TABLE finance_payout_batches DROP CONSTRAINT IF EXISTS payout_distinct_second;

DROP FUNCTION IF EXISTS solob_separation_of_duties();
DROP FUNCTION IF EXISTS solob_copy_org();
DROP FUNCTION IF EXISTS solob_queue_visible(TEXT, TEXT);
DROP FUNCTION IF EXISTS solob_run_visible(TEXT, TEXT);
DROP FUNCTION IF EXISTS solob_org_visible(TEXT);

ALTER TABLE human_tasks DROP COLUMN IF EXISTS requester_id;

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
    EXECUTE format('ALTER TABLE %I DROP COLUMN IF EXISTS org_id', t);
  END LOOP;
END $$;
