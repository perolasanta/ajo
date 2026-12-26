"""Member Telegram link tokens (unit 3e-1).

Copies the staff telegram_link_tokens pattern (migration 0024) for
members: hashed single-use codes an officer or treasurer creates so a
member can link their chat with /start CODE. The link itself lands in
member_telegram_links (migration 0052).

Revision ID: 0053
Revises: 0052
"""

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE member_telegram_link_tokens (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
          member_id uuid NOT NULL,
          token_hash bytea NOT NULL CHECK (octet_length(token_hash) = 32),
          expires_at timestamptz NOT NULL,
          used_at timestamptz,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (cooperative_id, token_hash),
          FOREIGN KEY (cooperative_id, member_id)
            REFERENCES members(cooperative_id, id),
          FOREIGN KEY (cooperative_id, created_by)
            REFERENCES users(cooperative_id, id)
        )"""
    )
    op.execute(
        "CREATE INDEX member_telegram_link_tokens_member_created_idx "
        "ON member_telegram_link_tokens(cooperative_id, member_id, created_at)"
    )
    op.execute("ALTER TABLE member_telegram_link_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE member_telegram_link_tokens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY member_telegram_link_tokens_cooperative_isolation "
        "ON member_telegram_link_tokens "
        "USING (cooperative_id = app_current_cooperative_id()) "
        "WITH CHECK (cooperative_id = app_current_cooperative_id())"
    )
    op.execute(
        """DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ajo_app') THEN
          GRANT SELECT, INSERT, UPDATE ON member_telegram_link_tokens TO ajo_app;
        END IF; END $$"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE member_telegram_link_tokens")
