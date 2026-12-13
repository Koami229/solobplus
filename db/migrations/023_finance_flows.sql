-- Finance documents, reconciliation and simulated payments. Additive.
-- No rate, client, invoice reference or payment provider is inserted.
-- NULL flow_config means the value is not configured.

CREATE TABLE IF NOT EXISTS finance_documents (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('payable', 'receivable', 'statement', 'purchase_order', 'receipt')),
  source_text TEXT NOT NULL,
  filename TEXT,
  submitted_by TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  extracted JSONB NOT NULL DEFAULT '{}'::jsonb,
  instance_id TEXT REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS finance_invoices (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES finance_documents (id) ON DELETE RESTRICT,
  instance_id TEXT NOT NULL REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  direction TEXT NOT NULL,
  counterparty TEXT,
  reference TEXT,
  amount_minor BIGINT,
  currency TEXT NOT NULL DEFAULT 'USD',
  purchase_order_ref TEXT,
  receipt_ref TEXT,
  payment_coordinates TEXT,
  status TEXT NOT NULL,
  UNIQUE (instance_id)
);

CREATE TABLE IF NOT EXISTS finance_statement_lines (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES finance_documents (id) ON DELETE RESTRICT,
  reference TEXT NOT NULL,
  amount_minor BIGINT NOT NULL,
  match_status TEXT NOT NULL,
  detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS finance_reconciliations (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES finance_documents (id) ON DELETE RESTRICT,
  match_status TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS finance_anomalies (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES finance_documents (id) ON DELETE RESTRICT,
  instance_id TEXT NOT NULL REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  code TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (instance_id, code)
);

CREATE TABLE IF NOT EXISTS finance_payments (
  id TEXT PRIMARY KEY,
  invoice_id TEXT REFERENCES finance_invoices (id) ON DELETE RESTRICT,
  payout_batch_id TEXT,
  amount_minor BIGINT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'USD',
  provider_mode TEXT NOT NULL DEFAULT 'DISABLED_NO_LIVE_TRANSFER',
  status TEXT NOT NULL CHECK (status IN ('SIMULATED', 'VOID_SIMULATED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS finance_payout_batches (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL UNIQUE REFERENCES workflow_runs (id) ON DELETE RESTRICT,
  opened_by TEXT NOT NULL,
  compensation_ids JSONB NOT NULL,
  amount_minor BIGINT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'USD',
  first_approver TEXT,
  second_approver TEXT,
  status TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('finance.variance.tolerance_pct', NULL, 'percent'),
  ('finance.reminder.days', NULL, 'days'),
  ('finance.payment.provider', NULL, 'provider'),
  ('finance.mobile_money', NULL, 'provider'),
  ('finance.extraction.model', NULL, 'model')
ON CONFLICT (key) DO NOTHING;

GRANT SELECT, INSERT, UPDATE ON
  finance_documents, finance_invoices, finance_statement_lines, finance_reconciliations,
  finance_anomalies, finance_payments, finance_payout_batches
  TO solob_app, solob_worker;
-- Statement lines are recomputed from the pasted text. The other finance tables are insert-only.
GRANT DELETE ON finance_statement_lines TO solob_app, solob_worker;
GRANT SELECT ON
  finance_documents, finance_invoices, finance_statement_lines, finance_reconciliations,
  finance_anomalies, finance_payments, finance_payout_batches
  TO solob_readonly;
