-- Email journal and opt-out. The existing notifications table stays the in-app list.
-- Real SMTP is not configured here.

CREATE TABLE IF NOT EXISTS notice_dispatches (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('simulated', 'sent', 'opt_out')),
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_notice_dispatches_user ON notice_dispatches (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS notification_opt_outs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE outbox DROP CONSTRAINT IF EXISTS outbox_status_check;
ALTER TABLE outbox ADD CONSTRAINT outbox_status_check
  CHECK (status IN ('held', 'logged', 'sent', 'simulated'));

ALTER TABLE notice_dispatches ENABLE ROW LEVEL SECURITY;
ALTER TABLE notice_dispatches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS notice_dispatches_owner ON notice_dispatches;
CREATE POLICY notice_dispatches_owner ON notice_dispatches
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR user_id = current_setting('app.user_id', true)
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR user_id = current_setting('app.user_id', true)
  );

ALTER TABLE notification_opt_outs ENABLE ROW LEVEL SECURITY;
ALTER TABLE notification_opt_outs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS opt_out_owner ON notification_opt_outs;
CREATE POLICY opt_out_owner ON notification_opt_outs
  USING (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR user_id = current_setting('app.user_id', true)
  )
  WITH CHECK (
    current_setting('app.staff', true) IN ('1', 'on')
    OR current_user = 'solob_worker'
    OR user_id = current_setting('app.user_id', true)
  );

GRANT SELECT, INSERT ON notice_dispatches, notification_opt_outs TO solob_app, solob_worker;
GRANT SELECT ON notice_dispatches, notification_opt_outs TO solob_readonly;
