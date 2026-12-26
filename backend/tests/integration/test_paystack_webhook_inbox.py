"""Paystack webhook inbox through the real HTTP endpoint and database."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from app.core.config import get_settings
from app.core.db import asyncpg_dsn, dispose_engine
from app.core.errors import Conflict, Forbidden
from app.domains.payments import service
from app.main import create_app
from tests.integration.test_members import session, setup_tenant

pytestmark = pytest.mark.db

SECRET = "sk_test_unit2_webhook_secret"


@pytest.fixture(autouse=True)
async def webhook_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", SECRET)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example.test")
    get_settings.cache_clear()
    await dispose_engine()
    yield
    get_settings.cache_clear()
    await dispose_engine()


@pytest.fixture
async def db(test_database) -> asyncpg.Connection:
    connection = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    assert await connection.fetchval("SELECT current_user") == "ajo_app"
    yield connection
    await connection.close()


async def _set_tenant(db: asyncpg.Connection, cooperative_id: uuid.UUID) -> None:
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))


async def _seed_collection(
    db: asyncpg.Connection,
    *,
    reference: str,
    subaccount_code: str,
    expected_amount_kobo: int = 500_000,
    channel: str = "card",
):
    cooperative_id, officer, treasurer, member_id, _accounts = await setup_tenant(db)
    await _set_tenant(db, cooperative_id)
    await db.execute(
        "INSERT INTO tenant_directory(slug, cooperative_id) VALUES($1, $2)",
        f"paystack-{cooperative_id.hex}",
        cooperative_id,
    )
    await db.execute(
        "INSERT INTO payment_provider_accounts"
        "(cooperative_id, provider, subaccount_code, status, created_by) "
        "VALUES($1, 'paystack', $2, 'active', $3)",
        cooperative_id,
        subaccount_code,
        officer,
    )
    request_id = uuid.uuid4()
    await db.execute(
        "INSERT INTO payment_collection_requests"
        "(id, cooperative_id, member_id, purpose, expected_amount_kobo, reference, "
        " channel, expires_at, created_by) "
        "VALUES($1, $2, $3, 'savings', $4, $5, $6, $7, $8)",
        request_id,
        cooperative_id,
        member_id,
        expected_amount_kobo,
        reference,
        channel,
        datetime.now(UTC) + timedelta(hours=24),
        officer,
    )
    return cooperative_id, officer, treasurer, member_id, request_id


def _payload(
    *,
    reference: str,
    subaccount_code: str,
    amount_kobo: int = 500_000,
    event: str = "charge.success",
    channel: str = "card",
) -> bytes:
    body: dict[str, Any] = {
        "event": event,
        "data": {
            "reference": reference,
            "status": "success",
            "amount": amount_kobo,
            "fees": 7_500,
            "channel": channel,
            "paid_at": "2026-12-24T10:00:00.000Z",
            "subaccount": {"subaccount_code": subaccount_code},
        },
    }
    return json.dumps(body, separators=(",", ":")).encode()


def _signature(raw_body: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()


async def _post(raw_body: bytes, signature: str | None) -> httpx.Response:
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["x-paystack-signature"] = signature
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="https://test.local"
    ) as client:
        return await client.post("/webhooks/paystack", content=raw_body, headers=headers)


async def _count(db: asyncpg.Connection, cooperative_id: uuid.UUID, table: str) -> int:
    await _set_tenant(db, cooperative_id)
    value = await db.fetchval(
        f"SELECT count(*) FROM {table} WHERE cooperative_id=$1",  # noqa: S608
        cooperative_id,
    )
    return int(value)


async def test_valid_signature_creates_one_pending_payment(db: asyncpg.Connection) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, _officer, _treasurer, member_id, request_id = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_valid"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_valid")

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 200, response.text
    await _set_tenant(db, cooperative_id)
    payment = await db.fetchrow("SELECT * FROM payments WHERE cooperative_id=$1", cooperative_id)
    assert payment is not None
    assert payment["member_id"] == member_id
    assert payment["status"] == "pending"
    assert payment["channel"] == "paystack"
    assert payment["provider"] == "paystack"
    assert payment["provider_reference"] == reference
    assert payment["amount_kobo"] == 500_000
    assert payment["gross_amount_kobo"] == 500_000
    assert payment["net_amount_kobo"] == 492_500
    assert payment["fee_kobo"] == 7_500
    assert payment["ledger_entry_id"] is None
    assert payment["provider_event_id"] is not None
    event = await db.fetchrow(
        "SELECT processing_status, payment_id, signature_valid "
        "FROM payment_provider_events WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert event is not None
    assert event["processing_status"] == "matched"
    assert event["payment_id"] == payment["id"]
    assert event["signature_valid"] is True
    request = await db.fetchrow(
        "SELECT status, payment_id FROM payment_collection_requests "
        "WHERE cooperative_id=$1 AND id=$2",
        cooperative_id,
        request_id,
    )
    assert request is not None
    assert request["status"] == "paid"
    assert request["payment_id"] == payment["id"]
    assert await _count(db, cooperative_id, "journal_entries") == 0
    await _set_tenant(db, cooperative_id)
    notifications = await db.fetchval(
        "SELECT count(*) FROM notifications WHERE cooperative_id=$1 "
        "AND kind='payment_confirmation' AND entity_id=$2",
        cooperative_id,
        payment["id"],
    )
    assert notifications >= 1
    actions = {
        row["action"]
        for row in await db.fetch(
            "SELECT action FROM audit_logs WHERE cooperative_id=$1", cooperative_id
        )
    }
    assert "payment_provider_event_received" in actions
    assert "payment_provider_event_matched" in actions


async def test_duplicate_delivery_creates_one_payment(db: asyncpg.Connection) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, *_rest = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_duplicate"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_duplicate")

    first = await _post(raw_body, _signature(raw_body))
    second = await _post(raw_body, _signature(raw_body))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert await _count(db, cooperative_id, "payments") == 1
    assert await _count(db, cooperative_id, "payment_provider_events") == 1


async def test_wrong_signature_stores_nothing(db: asyncpg.Connection) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, *_rest = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_bad_signature"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_bad_signature")

    response = await _post(raw_body, _signature(raw_body, "wrong-secret"))

    assert response.status_code == 401, response.text
    assert await _count(db, cooperative_id, "payments") == 0
    assert await _count(db, cooperative_id, "payment_provider_events") == 0


async def test_missing_secret_returns_503(
    db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "")
    get_settings.cache_clear()
    raw_body = _payload(reference="ajo-unconfigured", subaccount_code="ACCT_none")

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 503, response.text


async def test_unknown_subaccount_is_unmatched_without_payment(
    db: asyncpg.Connection,
) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, *_rest = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_known"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_unknown")

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 200, response.text
    assert await _count(db, cooperative_id, "payments") == 0
    await _set_tenant(db, cooperative_id)
    status = await db.fetchval(
        "SELECT processing_status FROM payment_provider_events WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert status == "unmatched"


async def test_unsupported_event_is_ignored(db: asyncpg.Connection) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, *_rest = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_unsupported"
    )
    raw_body = _payload(
        reference=reference, subaccount_code="ACCT_unsupported", event="transfer.success"
    )

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 200, response.text
    assert await _count(db, cooperative_id, "payments") == 0
    await _set_tenant(db, cooperative_id)
    status = await db.fetchval(
        "SELECT processing_status FROM payment_provider_events WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert status == "ignored"


async def test_amount_mismatch_stays_pending_with_visible_reason(
    db: asyncpg.Connection,
) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_id, *_rest = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_mismatch"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_mismatch", amount_kobo=450_000)

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 200, response.text
    await _set_tenant(db, cooperative_id)
    payment = await db.fetchrow(
        "SELECT status, amount_kobo, mismatch_reason, ledger_entry_id "
        "FROM payments WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert payment is not None
    assert payment["status"] == "pending"
    assert payment["amount_kobo"] == 450_000
    assert payment["mismatch_reason"]
    assert "500000" in payment["mismatch_reason"]
    assert "450000" in payment["mismatch_reason"]
    assert payment["ledger_entry_id"] is None
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_system_user_cannot_confirm_and_other_staff_can(
    db: asyncpg.Connection,
) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    # The seeded collection request was created by the officer, who is a maker
    # of the payment it produces and so cannot confirm it either; a different
    # staff member (the treasurer) confirms.
    cooperative_id, officer, treasurer, _member_id, _request_id = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_confirm"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_confirm")
    response = await _post(raw_body, _signature(raw_body))
    assert response.status_code == 200, response.text

    await _set_tenant(db, cooperative_id)
    payment = await db.fetchrow(
        "SELECT id, recorded_by FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment is not None
    system_user_id = payment["recorded_by"]
    assert system_user_id not in {officer}
    with pytest.raises((Conflict, Forbidden)):
        await service.confirm_payment(
            session(cooperative_id, system_user_id, "officer"),
            payment["id"],
            "confirm-system",
        )
    confirmed = await service.confirm_payment(
        session(cooperative_id, treasurer, "treasurer"), payment["id"], "confirm-treasurer"
    )
    assert confirmed["status"] == "confirmed"


async def test_webhook_never_creates_data_in_other_cooperative(
    db: asyncpg.Connection,
) -> None:
    reference = f"ajo-{uuid.uuid4().hex}"
    cooperative_a, *_rest_a = await _seed_collection(
        db, reference=reference, subaccount_code="ACCT_tenant_a"
    )
    cooperative_b, *_rest_b = await _seed_collection(
        db, reference=f"ajo-{uuid.uuid4().hex}", subaccount_code="ACCT_tenant_b"
    )
    raw_body = _payload(reference=reference, subaccount_code="ACCT_tenant_a")

    response = await _post(raw_body, _signature(raw_body))

    assert response.status_code == 200, response.text
    assert await _count(db, cooperative_a, "payments") == 1
    assert await _count(db, cooperative_b, "payments") == 0
    assert await _count(db, cooperative_b, "payment_provider_events") == 0
    assert await _count(db, cooperative_b, "journal_entries") == 0
