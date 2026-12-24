"""Add visible amount-mismatch reason to payments (Paystack unit 2).

Revision ID: 0050
Revises: 0049
"""

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE payments ADD COLUMN mismatch_reason text")
    op.execute(
        "ALTER TABLE payments ADD CONSTRAINT payments_mismatch_reason_check "
        "CHECK (mismatch_reason IS NULL OR char_length(btrim(mismatch_reason)) > 0)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE payments DROP CONSTRAINT payments_mismatch_reason_check")
    op.execute("ALTER TABLE payments DROP COLUMN mismatch_reason")
