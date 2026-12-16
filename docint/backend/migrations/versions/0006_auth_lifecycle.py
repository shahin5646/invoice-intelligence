"""Add self-serve auth lifecycle columns, revoked_tokens, and SECURITY DEFINER functions."""

from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"

SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    raw = op.get_bind().connection.driver_connection
    raw.execute((SQL / "0006_auth_lifecycle.sql").read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_confirm_password_reset(text, text);")
    op.execute("DROP FUNCTION IF EXISTS auth_request_password_reset(text, text, timestamptz);")
    op.execute("DROP FUNCTION IF EXISTS auth_verify_email(text);")
    op.execute("DROP FUNCTION IF EXISTS auth_signup_user(uuid, text, uuid, text, text, text, text);")
    op.execute("DROP TABLE IF EXISTS revoked_tokens;")
    op.execute(
        """ALTER TABLE users
           DROP COLUMN IF EXISTS reset_expires_at,
           DROP COLUMN IF EXISTS reset_token_hash,
           DROP COLUMN IF EXISTS verification_token_hash,
           DROP COLUMN IF EXISTS email_verified,
           DROP COLUMN IF EXISTS email;"""
    )
