-- Historique des modifications de montant. Ajout seul : une ligne par changement.
-- Ancien montant, nouveau montant, auteur, motif et horodatage restent. Rien n'est écrasé.
-- Les rôles d'exécution peuvent lire et ajouter. Ils ne peuvent ni modifier ni supprimer.

CREATE TABLE IF NOT EXISTS flow_amount_revisions (
  id TEXT PRIMARY KEY,
  instance_id TEXT NOT NULL REFERENCES workflow_runs (id) ON DELETE CASCADE,
  purpose TEXT NOT NULL,
  previous_amount_minor BIGINT NOT NULL CHECK (previous_amount_minor >= 0),
  new_amount_minor BIGINT NOT NULL CHECK (new_amount_minor >= 0),
  currency TEXT NOT NULL DEFAULT 'USD' CHECK (currency IN ('USD', 'XOF')),
  reason TEXT NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 2000),
  actor_id TEXT NOT NULL,
  actor_role TEXT NOT NULL,
  approval_revoked BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (previous_amount_minor <> new_amount_minor)
);

CREATE INDEX IF NOT EXISTS idx_flow_amount_revisions_instance
  ON flow_amount_revisions (instance_id, created_at);

REVOKE UPDATE, DELETE ON TABLE flow_amount_revisions FROM solob_app, solob_worker;
GRANT SELECT, INSERT ON TABLE flow_amount_revisions TO solob_app, solob_worker;
GRANT SELECT ON TABLE flow_amount_revisions TO solob_readonly;
