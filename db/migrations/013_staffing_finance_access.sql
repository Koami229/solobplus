-- Staffing adjustments. Additive.
-- Role finance = Comptabilité et Finance. Distinct from admin, operator and reviewer.
-- No amount threshold is consulted. Every amount needs this role before it takes effect.
-- Currency of record for new amounts is USD. XOF remains a permitted code for later.

ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_role_check;

ALTER TABLE public.users ADD CONSTRAINT users_role_check CHECK (
  role IN ('student', 'teacher', 'org_client', 'contributor', 'reviewer', 'operator', 'admin', 'finance')
);

CREATE TABLE IF NOT EXISTS flow_attempts (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  step TEXT NOT NULL,
  attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
  score_percent NUMERIC(5,2) NOT NULL,
  passed BOOLEAN NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (instance_id, step, attempt_no)
);

CREATE TABLE IF NOT EXISTS flow_amounts (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  purpose TEXT NOT NULL,
  amount_minor BIGINT,
  currency TEXT NOT NULL DEFAULT 'USD' CHECK (currency IN ('USD', 'XOF')),
  entered_by TEXT,
  entered_at TIMESTAMPTZ,
  finance_approved_by TEXT,
  finance_approved_at TIMESTAMPTZ,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (instance_id, purpose)
);

CREATE TABLE IF NOT EXISTS flow_access_codes (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_flow_access_codes_email ON flow_access_codes (email, created_at DESC);

CREATE TABLE IF NOT EXISTS flow_access_sessions (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  email TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS flow_access_failures (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL,
  ip_key TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_flow_access_failures_email ON flow_access_failures (email, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_flow_access_failures_ip ON flow_access_failures (ip_key, created_at DESC);

CREATE TABLE IF NOT EXISTS flow_access_requests (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL,
  ip_key TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_flow_access_requests_email ON flow_access_requests (email, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_flow_access_requests_ip ON flow_access_requests (ip_key, created_at DESC);

CREATE TABLE IF NOT EXISTS flow_outbox (
  id TEXT PRIMARY KEY,
  to_email TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'held' CHECK (status IN ('held', 'logged', 'sent')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  sent_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS flow_timers (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  wake_at TIMESTAMPTZ NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  fired_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('amounts.currency', 'USD', 'ISO-4217'),
  ('approval.amount.staffing_mission_usd', NULL, 'USD'),
  ('approval.amount.sales_proposal_usd', NULL, 'USD'),
  ('approval.amount.expense_usd', NULL, 'USD')
ON CONFLICT (key) DO NOTHING;
