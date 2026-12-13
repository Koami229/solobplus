-- Sales CRM and the fields the qualification rules read. Additive.
-- No price, client, country or volume is inserted. Empty means the form did not say.

ALTER TABLE public_inquiries ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'quote';
ALTER TABLE public_inquiries DROP CONSTRAINT IF EXISTS public_inquiries_origin_check;
ALTER TABLE public_inquiries ADD CONSTRAINT public_inquiries_origin_check
  CHECK (origin IN ('quote', 'contact', 'closer', 'talent'));

ALTER TABLE public_inquiries ADD COLUMN IF NOT EXISTS country TEXT NOT NULL DEFAULT '';
ALTER TABLE public_inquiries ADD COLUMN IF NOT EXISTS volume_text TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS crm_accounts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  country TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS crm_contacts (
  id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL REFERENCES crm_accounts (id),
  full_name TEXT NOT NULL,
  email TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (account_id, email)
);

CREATE TABLE IF NOT EXISTS crm_opportunities (
  id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL REFERENCES crm_accounts (id),
  contact_id TEXT NOT NULL REFERENCES crm_contacts (id),
  instance_id TEXT NOT NULL UNIQUE REFERENCES workflow_runs (id),
  title TEXT NOT NULL,
  stage TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS crm_activities (
  id TEXT PRIMARY KEY,
  opportunity_id TEXT NOT NULL REFERENCES crm_opportunities (id),
  kind TEXT NOT NULL,
  summary TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO flow_config (key, value_text, unit) VALUES
  ('sales.volume.minimum', NULL, 'declared'),
  ('sales.organization.country', NULL, 'ISO-3166')
ON CONFLICT (key) DO NOTHING;

GRANT SELECT, INSERT, UPDATE ON crm_accounts, crm_contacts, crm_opportunities, crm_activities
  TO solob_app, solob_worker;
GRANT SELECT ON crm_accounts, crm_contacts, crm_opportunities, crm_activities TO solob_readonly;
