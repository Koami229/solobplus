-- SOLOB Flow — moteur de workflow (additive, idempotent).
-- Les seuils d'approbation en francs CFA sont des clés de configuration.
-- value_text NULL signifie « non défini » : aucune valeur n'est inventée ici.

CREATE TABLE IF NOT EXISTS flow_instances (
  id TEXT PRIMARY KEY,
  definition_key TEXT NOT NULL,
  definition_version INTEGER NOT NULL,
  subject_type TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'waiting', 'waiting_human', 'completed', 'rejected', 'failed')),
  current_step TEXT NOT NULL,
  context JSONB NOT NULL DEFAULT '{}'::jsonb,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_flow_instances_subject ON flow_instances (definition_key, subject_id);
CREATE INDEX IF NOT EXISTS idx_flow_instances_status ON flow_instances (status, updated_at);

CREATE TABLE IF NOT EXISTS flow_events (
  id BIGSERIAL PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  step TEXT NOT NULL,
  event_type TEXT NOT NULL,
  actor_id TEXT,
  actor_role TEXT,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_flow_events_instance ON flow_events (instance_id, id);

CREATE TABLE IF NOT EXISTS flow_jobs (
  id BIGSERIAL PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  step TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done', 'dead')),
  available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts >= 1),
  locked_at TIMESTAMPTZ,
  locked_by TEXT,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_flow_jobs_pending ON flow_jobs (status, available_at);

CREATE TABLE IF NOT EXISTS flow_approvals (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES flow_instances (id) ON DELETE CASCADE,
  step TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
  decided_by TEXT,
  reason TEXT CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 2000),
  decided_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (instance_id, step)
);

CREATE TABLE IF NOT EXISTS flow_access_tokens (
  instance_id TEXT PRIMARY KEY REFERENCES flow_instances (id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS flow_commands (
  idempotency_key TEXT PRIMARY KEY,
  instance_id TEXT,
  command TEXT NOT NULL,
  http_status INTEGER NOT NULL,
  result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS flow_config (
  key TEXT PRIMARY KEY,
  value_text TEXT,
  unit TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('approval.amount.staffing_mission_xof', NULL, 'XOF'),
  ('approval.amount.procurement_xof', NULL, 'XOF'),
  ('approval.amount.finance_payout_xof', NULL, 'XOF')
ON CONFLICT (key) DO NOTHING;
