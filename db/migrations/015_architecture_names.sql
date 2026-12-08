-- Forward rename onto the architecture names. Existing rows stay; only the names change.
-- workflow_runs, step_runs, step_jobs, human_tasks, timers, outbox.
-- approvals is a view of human_tasks (the same decision row, not a copy).
-- Money columns that store an integer amount become amount_minor. estimated_cost stays a distinct column.

ALTER TABLE flow_instances RENAME TO workflow_runs;
ALTER TABLE flow_events RENAME TO step_runs;
ALTER TABLE flow_jobs RENAME TO step_jobs;
ALTER TABLE flow_approvals RENAME TO human_tasks;
ALTER TABLE flow_timers RENAME TO timers;
ALTER TABLE flow_outbox RENAME TO outbox;

CREATE OR REPLACE VIEW approvals AS
  SELECT id, instance_id, step, status, decided_by, reason, decided_at, created_at
  FROM human_tasks;

CREATE TABLE IF NOT EXISTS workflow_definitions (
  definition_key TEXT NOT NULL,
  version INTEGER NOT NULL,
  body TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (definition_key, version)
);

CREATE TABLE IF NOT EXISTS rules_versions (
  id TEXT PRIMARY KEY,
  rule_key TEXT NOT NULL,
  version INTEGER NOT NULL,
  body TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (rule_key, version)
);

ALTER TABLE business_projects RENAME COLUMN budget_amount_cents TO amount_minor;
ALTER TABLE business_projects RENAME COLUMN estimated_cost_cents TO estimated_amount_minor;
ALTER TABLE business_tasks RENAME COLUMN compensation_cents TO amount_minor;
ALTER TABLE compensation_records RENAME COLUMN amount_cents TO amount_minor;

UPDATE workflow_runs
   SET context = (context - 'amount_cents') || jsonb_build_object('amount_minor', context->'amount_cents')
 WHERE context ? 'amount_cents';
