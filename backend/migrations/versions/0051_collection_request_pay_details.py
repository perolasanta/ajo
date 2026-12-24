"""Add collection-request pay details and statuses (Paystack unit 3).

Revision ID: 0051
Revises: 0050
"""

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("account_number", "text"),
    ("account_name", "text"),
    ("bank_name", "text"),
    ("checkout_url", "text"),
    ("provider_account_expires_at", "timestamptz"),
    ("paid_amount_kobo", "bigint"),
    ("failure_reason", "text"),
    ("idempotency_key", "text"),
    ("request_hash", "bytea"),
)


def upgrade() -> None:
    for name, column_type in _COLUMNS:
        op.execute(f"ALTER TABLE payment_collection_requests ADD COLUMN {name} {column_type}")
    for name in (
        "account_number",
        "account_name",
        "bank_name",
        "checkout_url",
        "failure_reason",
        "idempotency_key",
    ):
        op.execute(
            f"ALTER TABLE payment_collection_requests ADD CONSTRAINT "
            f"payment_collection_requests_{name}_check "
            f"CHECK ({name} IS NULL OR char_length(btrim({name})) > 0)"
        )
    op.execute(
        "ALTER TABLE payment_collection_requests ADD CONSTRAINT "
        "payment_collection_requests_paid_amount_check "
        "CHECK (paid_amount_kobo IS NULL OR paid_amount_kobo >= 0)"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests ADD CONSTRAINT "
        "payment_collection_requests_request_hash_check "
        "CHECK (request_hash IS NULL OR octet_length(request_hash) = 32)"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests "
        "DROP CONSTRAINT payment_collection_requests_status_check"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests ADD CONSTRAINT "
        "payment_collection_requests_status_check CHECK (status IN "
        "('open', 'paid', 'part_paid', 'expired', 'cancelled', 'failed'))"
    )
    op.execute(
        "CREATE UNIQUE INDEX payment_collection_requests_idempotency_idx "
        "ON payment_collection_requests (cooperative_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX payment_collection_requests_idempotency_idx")
    op.execute(
        "ALTER TABLE payment_collection_requests "
        "DROP CONSTRAINT payment_collection_requests_status_check"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests ADD CONSTRAINT "
        "payment_collection_requests_status_check CHECK (status IN "
        "('open', 'paid', 'expired', 'cancelled'))"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests "
        "DROP CONSTRAINT payment_collection_requests_request_hash_check"
    )
    op.execute(
        "ALTER TABLE payment_collection_requests "
        "DROP CONSTRAINT payment_collection_requests_paid_amount_check"
    )
    for name in (
        "account_number",
        "account_name",
        "bank_name",
        "checkout_url",
        "failure_reason",
        "idempotency_key",
    ):
        op.execute(
            f"ALTER TABLE payment_collection_requests "
            f"DROP CONSTRAINT payment_collection_requests_{name}_check"
        )
    for name, _column_type in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE payment_collection_requests DROP COLUMN {name}")
