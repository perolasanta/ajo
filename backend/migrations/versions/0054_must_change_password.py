"""must_change_password on users (staff accounts unit).

Admin-created accounts and admin password resets set this flag; while it is
true the user can only reach the change-password endpoint. Existing sessions
are revoked through user_sessions.revoked_at, so no token-version column is
needed.

Revision ID: 0054
Revises: 0053
"""

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN must_change_password boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN must_change_password")
