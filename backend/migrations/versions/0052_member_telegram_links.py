"""Member Telegram links for pay-details messages (Paystack unit 3d).

No member Telegram binding existed: telegram_links is staff users only.
This table records a member's linked chat (the linking flow itself is
unit 3e); until a row exists the member is "not on Telegram".

Revision ID: 0052
Revises: 0051
"""

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE member_telegram_links (
          cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
          member_id uuid NOT NULL,
          chat_id text NOT NULL UNIQUE
            CHECK (char_length(btrim(chat_id)) > 0),
          linked_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (cooperative_id, member_id),
          FOREIGN KEY (cooperative_id, member_id)
            REFERENCES members(cooperative_id, id)
        )"""
    )
    op.execute("ALTER TABLE member_telegram_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE member_telegram_links FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY member_telegram_links_cooperative_isolation "
        "ON member_telegram_links "
        "USING (cooperative_id = app_current_cooperative_id()) "
        "WITH CHECK (cooperative_id = app_current_cooperative_id())"
    )
    op.execute(
        """DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ajo_app') THEN
          GRANT SELECT, INSERT, DELETE ON member_telegram_links TO ajo_app;
        END IF; END $$"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE member_telegram_links")
