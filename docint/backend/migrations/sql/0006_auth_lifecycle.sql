ALTER TABLE users
  ADD COLUMN IF NOT EXISTS email text UNIQUE,
  ADD COLUMN IF NOT EXISTS email_verified boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS verification_token_hash text,
  ADD COLUMN IF NOT EXISTS reset_token_hash text,
  ADD COLUMN IF NOT EXISTS reset_expires_at timestamptz;

CREATE TABLE IF NOT EXISTS revoked_tokens (
  jti text PRIMARY KEY,
  expires_at timestamptz NOT NULL
);

GRANT SELECT, INSERT, DELETE ON revoked_tokens TO docint_api;

CREATE OR REPLACE FUNCTION auth_signup_user(
  p_tenant_id uuid,
  p_tenant_name text,
  p_user_id uuid,
  p_username text,
  p_email text,
  p_password_hash text,
  p_verification_token_hash text
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO tenants (id, name, config) VALUES (p_tenant_id, p_tenant_name, '{}'::jsonb);
  INSERT INTO users (
    id, tenant_id, username, email, password_hash, role, active,
    email_verified, verification_token_hash
  )
  VALUES (
    p_user_id, p_tenant_id, p_username, p_email, p_password_hash, 'admin', true,
    false, p_verification_token_hash
  );
END;
$$;

CREATE OR REPLACE FUNCTION auth_verify_email(p_token_hash text)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_user_id uuid;
BEGIN
  UPDATE users
  SET email_verified = true, verification_token_hash = NULL
  WHERE verification_token_hash = p_token_hash
  RETURNING id INTO v_user_id;
  RETURN v_user_id;
END;
$$;

CREATE OR REPLACE FUNCTION auth_request_password_reset(
  p_email text,
  p_reset_hash text,
  p_expires_at timestamptz
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_user_id uuid;
BEGIN
  UPDATE users
  SET reset_token_hash = p_reset_hash, reset_expires_at = p_expires_at
  WHERE email = p_email AND active = true
  RETURNING id INTO v_user_id;
  RETURN v_user_id;
END;
$$;

CREATE OR REPLACE FUNCTION auth_confirm_password_reset(
  p_reset_hash text,
  p_new_password_hash text
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_user_id uuid;
BEGIN
  UPDATE users
  SET password_hash = p_new_password_hash,
      reset_token_hash = NULL,
      reset_expires_at = NULL
  WHERE reset_token_hash = p_reset_hash
    AND reset_expires_at IS NOT NULL
    AND reset_expires_at > now()
  RETURNING id INTO v_user_id;
  RETURN v_user_id;
END;
$$;

REVOKE ALL ON FUNCTION auth_signup_user(uuid, text, uuid, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_signup_user(uuid, text, uuid, text, text, text, text) TO docint_api;

REVOKE ALL ON FUNCTION auth_verify_email(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_verify_email(text) TO docint_api;

REVOKE ALL ON FUNCTION auth_request_password_reset(text, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_request_password_reset(text, text, timestamptz) TO docint_api;

REVOKE ALL ON FUNCTION auth_confirm_password_reset(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_confirm_password_reset(text, text) TO docint_api;
