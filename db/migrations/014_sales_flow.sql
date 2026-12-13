-- Sales flow. Additive. Amounts stay in USD cents and still require the finance role.
-- No threshold is inserted.

CREATE TABLE IF NOT EXISTS flow_proposals (
  instance_id TEXT PRIMARY KEY REFERENCES flow_instances (id) ON DELETE CASCADE,
  category TEXT,
  draft_text TEXT NOT NULL DEFAULT '',
  questions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  completeness INTEGER NOT NULL DEFAULT 0 CHECK (completeness BETWEEN 0 AND 100),
  sent_at TIMESTAMPTZ,
  outcome TEXT NOT NULL DEFAULT 'open' CHECK (outcome IN ('open', 'won', 'lost')),
  outcome_reason TEXT,
  project_id TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
