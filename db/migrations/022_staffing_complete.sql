-- Staffing offer, screening notes and onboarding checklist. Additive.
-- No rate, timezone or calendar is stored. NULL means not configured.

CREATE TABLE IF NOT EXISTS staffing_checklist_items (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  item_key TEXT NOT NULL,
  label TEXT NOT NULL,
  confirmed_by TEXT,
  confirmed_at TIMESTAMPTZ,
  UNIQUE (instance_id, item_key)
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('staffing.offer.rate_usd', NULL, 'USD'),
  ('staffing.timezone', NULL, 'IANA'),
  ('staffing.interview.calendar', NULL, 'provider'),
  ('staffing.interview.reminder_days', NULL, 'days'),
  ('staffing.mobile_money', NULL, 'provider')
ON CONFLICT (key) DO NOTHING;

GRANT SELECT, INSERT, UPDATE ON staffing_checklist_items TO solob_app, solob_worker;
GRANT SELECT ON staffing_checklist_items TO solob_readonly;
