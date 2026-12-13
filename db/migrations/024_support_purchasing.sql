-- Short support tickets and purchase requests. Additive.
-- No supplier, price, client, SLA or reminder delay is inserted.
-- NULL flow_config means the value is not configured.

CREATE TABLE IF NOT EXISTS support_tickets (
  id TEXT PRIMARY KEY,
  submitted_by TEXT NOT NULL,
  source_text TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  instance_id TEXT REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS purchase_requests (
  id TEXT PRIMARY KEY,
  submitted_by TEXT NOT NULL,
  source_text TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  instance_id TEXT REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS purchase_orders (
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL REFERENCES purchase_requests (id) ON DELETE RESTRICT,
  instance_id TEXT NOT NULL UNIQUE REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  supplier TEXT,
  amount_minor BIGINT,
  currency TEXT NOT NULL DEFAULT 'USD',
  reference TEXT,
  delivery_date TEXT,
  late BOOLEAN NOT NULL DEFAULT FALSE,
  status TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('support.sla.hours', NULL, 'hours'),
  ('support.reply.transport', NULL, 'provider'),
  ('purchasing.reminder.days', NULL, 'days'),
  ('purchasing.budget.default_usd', NULL, 'USD')
ON CONFLICT (key) DO NOTHING;

GRANT SELECT, INSERT, UPDATE ON support_tickets, purchase_requests, purchase_orders
  TO solob_app, solob_worker;
GRANT SELECT ON support_tickets, purchase_requests, purchase_orders TO solob_readonly;
