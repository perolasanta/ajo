"""Add Paystack collection provider schema (delivery unit 1).

Revision ID: 0049
Revises: 0048
"""

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

_TABLES = (
    "payment_provider_accounts",
    "payment_collection_requests",
    "payment_provider_events",
)


def _tenant_table(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""CREATE POLICY {table}_cooperative_isolation ON {table}
            USING (cooperative_id = app_current_cooperative_id())
            WITH CHECK (cooperative_id = app_current_cooperative_id())"""
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE payment_provider_accounts (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
            provider text NOT NULL CHECK (char_length(btrim(provider)) > 0),
            subaccount_code text CHECK (
                subaccount_code IS NULL OR char_length(btrim(subaccount_code)) > 0
            ),
            settlement_bank_code text CHECK (
                settlement_bank_code IS NULL
                OR char_length(btrim(settlement_bank_code)) > 0
            ),
            settlement_account_last4 text CHECK (
                settlement_account_last4 IS NULL
                OR settlement_account_last4 ~ '^[0-9]{4}$'
            ),
            status text NOT NULL DEFAULT 'pending' CHECK (
                status IN ('pending', 'active', 'disabled')
            ),
            created_by uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (cooperative_id, id),
            UNIQUE (cooperative_id, provider),
            FOREIGN KEY (cooperative_id, created_by) REFERENCES users(cooperative_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX payment_provider_accounts_status_idx "
        "ON payment_provider_accounts (cooperative_id, status)"
    )
    op.execute(
        """
        CREATE TABLE payment_collection_requests (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
            member_id uuid NOT NULL,
            purpose text NOT NULL CHECK (
                purpose IN ('savings', 'shares', 'dues', 'loan_repayment')
            ),
            loan_id uuid,
            expected_amount_kobo bigint NOT NULL CHECK (expected_amount_kobo > 0),
            provider text NOT NULL DEFAULT 'paystack'
                CHECK (char_length(btrim(provider)) > 0),
            reference text NOT NULL CHECK (char_length(btrim(reference)) > 0),
            channel text NOT NULL DEFAULT 'card' CHECK (
                channel IN ('card', 'bank_transfer', 'virtual_account')
            ),
            expires_at timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'open' CHECK (
                status IN ('open', 'paid', 'expired', 'cancelled')
            ),
            payment_id uuid,
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (cooperative_id, id),
            UNIQUE (cooperative_id, reference),
            FOREIGN KEY (cooperative_id, member_id) REFERENCES members(cooperative_id, id),
            FOREIGN KEY (cooperative_id, loan_id) REFERENCES loans(cooperative_id, id),
            FOREIGN KEY (cooperative_id, payment_id) REFERENCES payments(cooperative_id, id),
            FOREIGN KEY (cooperative_id, created_by) REFERENCES users(cooperative_id, id),
            CHECK ((purpose = 'loan_repayment' AND loan_id IS NOT NULL) OR
                   (purpose <> 'loan_repayment' AND loan_id IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX payment_collection_requests_status_idx "
        "ON payment_collection_requests (cooperative_id, status, expires_at)"
    )
    op.execute(
        "CREATE INDEX payment_collection_requests_member_idx "
        "ON payment_collection_requests (cooperative_id, member_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE payment_provider_events (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            cooperative_id uuid NOT NULL REFERENCES cooperatives(id),
            provider text NOT NULL CHECK (char_length(btrim(provider)) > 0),
            event_type text NOT NULL CHECK (char_length(btrim(event_type)) > 0),
            provider_reference text CHECK (
                provider_reference IS NULL
                OR char_length(btrim(provider_reference)) > 0
            ),
            raw_payload_hash bytea NOT NULL CHECK (octet_length(raw_payload_hash) = 32),
            payload jsonb NOT NULL,
            idempotency_key text NOT NULL CHECK (char_length(btrim(idempotency_key)) > 0),
            signature_valid boolean NOT NULL,
            processing_status text NOT NULL DEFAULT 'received' CHECK (
                processing_status IN ('received', 'matched', 'unmatched', 'ignored', 'failed')
            ),
            payment_id uuid,
            received_at timestamptz NOT NULL DEFAULT now(),
            processed_at timestamptz,
            PRIMARY KEY (cooperative_id, id),
            UNIQUE (cooperative_id, provider, idempotency_key),
            FOREIGN KEY (cooperative_id, payment_id) REFERENCES payments(cooperative_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX payment_provider_events_status_idx "
        "ON payment_provider_events (cooperative_id, processing_status, received_at)"
    )
    op.execute(
        "CREATE INDEX payment_provider_events_reference_idx "
        "ON payment_provider_events (cooperative_id, provider, provider_reference)"
    )
    op.execute("ALTER TABLE payments ADD COLUMN provider_event_id uuid")
    op.execute(
        "ALTER TABLE payments ADD COLUMN gross_amount_kobo bigint "
        "CHECK (gross_amount_kobo IS NULL OR gross_amount_kobo > 0)"
    )
    op.execute(
        "ALTER TABLE payments ADD COLUMN net_amount_kobo bigint "
        "CHECK (net_amount_kobo IS NULL OR net_amount_kobo >= 0)"
    )
    op.execute("ALTER TABLE payments ADD COLUMN settled_on date")
    op.execute(
        "ALTER TABLE payments ADD CONSTRAINT payments_provider_event_fk "
        "FOREIGN KEY (cooperative_id, provider_event_id) "
        "REFERENCES payment_provider_events(cooperative_id, id)"
    )
    for table in _TABLES:
        _tenant_table(table)
    op.execute(
        """DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ajo_app') THEN
            GRANT SELECT, INSERT, UPDATE ON payment_provider_accounts TO ajo_app;
            REVOKE DELETE, TRUNCATE ON payment_provider_accounts FROM ajo_app;
            GRANT SELECT, INSERT, UPDATE ON payment_collection_requests TO ajo_app;
            REVOKE DELETE, TRUNCATE ON payment_collection_requests FROM ajo_app;
            GRANT SELECT, INSERT, UPDATE ON payment_provider_events TO ajo_app;
            REVOKE DELETE, TRUNCATE ON payment_provider_events FROM ajo_app;
          END IF;
        END $$"""
    )


def downgrade() -> None:
    op.execute("ALTER TABLE payments DROP CONSTRAINT payments_provider_event_fk")
    op.execute("ALTER TABLE payments DROP COLUMN settled_on")
    op.execute("ALTER TABLE payments DROP COLUMN net_amount_kobo")
    op.execute("ALTER TABLE payments DROP COLUMN gross_amount_kobo")
    op.execute("ALTER TABLE payments DROP COLUMN provider_event_id")
    op.execute("DROP TABLE payment_provider_events")
    op.execute("DROP TABLE payment_collection_requests")
    op.execute("DROP TABLE payment_provider_accounts")
