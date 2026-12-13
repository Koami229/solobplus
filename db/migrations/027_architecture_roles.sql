-- Roles named in the architecture and missing from the check constraint.
-- No new table: existing grants and row-level policies stay as they are.
-- app.staff still marks a platform operator. These roles do not bypass RLS by themselves.

ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_role_check;

ALTER TABLE public.users ADD CONSTRAINT users_role_check CHECK (
  role IN (
    'student',
    'teacher',
    'org_client',
    'contributor',
    'reviewer',
    'operator',
    'admin',
    'finance',
    'commercial',
    'recruiter',
    'project_lead',
    'support_agent',
    'buyer'
  )
);
