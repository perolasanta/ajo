"""Member Telegram /pay draft state (Paystack unit 3e-3).

The bot conversation (purpose -> amount -> confirm) must survive restarts
and duplicate Telegram updates, so the draft lives in the database, one row
per linked member, expiring after 10 minutes. ``last_update_id`` makes a
replayed Telegram update a no-op. RLS and grants copy
member_telegram_links (migration 0052), plus UPDATE for step changes.

Revision ID: 0055
Revises: 0054
"""

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE member_telegram_pay_drafts (
          cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
          member_id uuid NOT NULL,
          chat_id text NOT NULL
            CHECK (char_length(btrim(chat_id)) > 0),
          step text NOT NULL CHECK (step IN ('purpose', 'amount', 'confirm')),
          purpose text CHECK (
            purpose IN ('savings', 'shares', 'dues', 'loan_repayment')
          ),
          loan_id uuid,
          amount_kobo bigint CHECK (amount_kobo IS NULL OR amount_kobo > 0),
          last_update_id bigint,
          expires_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (cooperative_id, member_id),
          FOREIGN KEY (cooperative_id, member_id)
            REFERENCES members(cooperative_id, id),
          FOREIGN KEY (cooperative_id, loan_id)
            REFERENCES loans(cooperative_id, id)
        )"""
    )
    op.execute("ALTER TABLE member_telegram_pay_drafts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE member_telegram_pay_drafts FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY member_telegram_pay_drafts_cooperative_isolation "
        "ON member_telegram_pay_drafts "
        "USING (cooperative_id = app_current_cooperative_id()) "
        "WITH CHECK (cooperative_id = app_current_cooperative_id())"
    )
    op.execute(
        """DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ajo_app') THEN
          GRANT SELECT, INSERT, UPDATE, DELETE ON member_telegram_pay_drafts TO ajo_app;
        END IF; END $$"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE member_telegram_pay_drafts")
