CREATE TABLE IF NOT EXISTS users (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  username text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('uploader','reviewer','approver','admin')),
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies WHERE tablename = 'users' AND policyname = 'tenant_isolation'
  ) THEN
    CREATE POLICY tenant_isolation ON users
      USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
  END IF;
END $$;

GRANT SELECT, INSERT, UPDATE ON users TO docint_api;
GRANT SELECT ON users TO docint_worker;
GRANT UPDATE (config) ON tenants TO docint_api;

CREATE OR REPLACE FUNCTION auth_lookup_user(p_username text)
RETURNS TABLE (
  id uuid,
  tenant_id uuid,
  password_hash text,
  role text,
  active boolean
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
  SELECT u.id, u.tenant_id, u.password_hash, u.role, u.active
  FROM users u
  WHERE u.username = p_username
  LIMIT 1;
$$;

REVOKE ALL ON FUNCTION auth_lookup_user(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_lookup_user(text) TO docint_api;
