"""Real-database checks for the Paystack collection schema (migration 0049).

Runs as the restricted ajo_app role: RLS isolation between two cooperatives
on each new table, webhook idempotency-key uniqueness, and no DELETE grant
on payment_provider_events.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from app.core.db import asyncpg_dsn
from tests.conftest import TenantSeed, create_tenant

pytestmark = pytest.mark.db


@pytest.fixture
async def db(test_database) -> asyncpg.Connection:
    connection = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    assert await connection.fetchval("SELECT current_user") == "ajo_app"
    yield connection
    await connection.close()


async def _set_tenant(db: asyncpg.Connection, cooperative_id: uuid.UUID) -> None:
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))


async def _seed_rows(db: asyncpg.Connection, seed: TenantSeed) -> uuid.UUID:
    """Insert one row into each new table for this tenant; return the event id."""
    await _set_tenant(db, seed.cooperative_id)
    assert seed.member_id is not None
    await db.execute(
        "INSERT INTO payment_provider_accounts"
        "(cooperative_id, provider, subaccount_code, status, created_by) "
        "VALUES($1, 'paystack', 'ACCT_test', 'active', $2)",
        seed.cooperative_id,
        seed.user_ids[0],
    )
    await db.execute(
        "INSERT INTO payment_collection_requests"
        "(cooperative_id, member_id, purpose, expected_amount_kobo, reference, "
        " channel, expires_at) VALUES($1, $2, 'savings', 500000, $3, 'card', $4)",
        seed.cooperative_id,
        seed.member_id,
        f"ref-{seed.cooperative_id.hex}",
        datetime.now(UTC) + timedelta(hours=24),
    )
    event_id = uuid.uuid4()
    await db.execute(
        "INSERT INTO payment_provider_events"
        "(id, cooperative_id, provider, event_type, provider_reference, "
        " raw_payload_hash, payload, idempotency_key, signature_valid) "
        "VALUES($1, $2, 'paystack', 'charge.success', $3, $4, $5::jsonb, $6, true)",
        event_id,
        seed.cooperative_id,
        f"ref-{seed.cooperative_id.hex}",
        hashlib.sha256(b"{}").digest(),
        json.dumps({"event": "charge.success"}),
        f"paystack:ref-{seed.cooperative_id.hex}:charge.success",
    )
    return event_id


@pytest.mark.parametrize(
    "table",
    [
        "payment_provider_accounts",
        "payment_collection_requests",
        "payment_provider_events",
    ],
)
async def test_new_tables_are_tenant_isolated(db: asyncpg.Connection, table: str) -> None:
    tenant_a = await create_tenant(db, slug_prefix="pay-a", include_member=True)
    tenant_b = await create_tenant(db, slug_prefix="pay-b", include_member=True)
    await _seed_rows(db, tenant_a)

    await _set_tenant(db, tenant_b.cooperative_id)
    visible = await db.fetchval(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
    assert visible == 0

    await _set_tenant(db, tenant_a.cooperative_id)
    own = await db.fetchval(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
    assert own == 1


async def test_webhook_idempotency_key_is_unique_per_provider(
    db: asyncpg.Connection,
) -> None:
    tenant = await create_tenant(db, slug_prefix="pay-idem", include_member=True)
    await _seed_rows(db, tenant)
    with pytest.raises(asyncpg.UniqueViolationError):
        await db.execute(
            "INSERT INTO payment_provider_events"
            "(cooperative_id, provider, event_type, raw_payload_hash, payload, "
            " idempotency_key, signature_valid) "
            "VALUES($1, 'paystack', 'charge.success', $2, $3::jsonb, $4, true)",
            tenant.cooperative_id,
            hashlib.sha256(b"{}").digest(),
            json.dumps({"event": "charge.success"}),
            f"paystack:ref-{tenant.cooperative_id.hex}:charge.success",
        )


async def test_ajo_app_cannot_delete_provider_events(db: asyncpg.Connection) -> None:
    tenant = await create_tenant(db, slug_prefix="pay-nodel", include_member=True)
    event_id = await _seed_rows(db, tenant)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await db.execute("DELETE FROM payment_provider_events WHERE id = $1", event_id)
