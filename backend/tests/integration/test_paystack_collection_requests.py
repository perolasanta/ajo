"""Paystack collection requests through HTTP, real DB, FakeProvider network."""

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

from app.api.auth import current_session, require_csrf
from app.api.payments import get_collection_provider
from app.core.config import get_settings
from app.core.db import asyncpg_dsn, dispose_engine
from app.domains.auth.service import CurrentSession
from app.domains.payments.providers import FakeProvider, ProviderDownError
from app.main import create_app
from tests.integration.test_members import setup_tenant

pytestmark = pytest.mark.db

SECRET = "sk_test_unit3_webhook_secret"
ROLES = ("officer", "treasurer", "admin", "auditor", "committee")


@pytest.fixture(autouse=True)
async def collection_settings(monkeypatch: pytest.MonkeyPatch):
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


class CountingFakeProvider(FakeProvider):
    def __init__(self, *, fail: bool = False) -> None:
        super().__init__(provider_code="paystack")
        self.calls = 0
        self.fail = fail

    async def create_collection_channel(self, **kwargs: Any):
        self.calls += 1
        if self.fail:
            raise ProviderDownError("Paystack is unavailable")
        return await super().create_collection_channel(**kwargs)


async def _seed(
    db: asyncpg.Connection,
    test_database,
    *,
    email: str | None = "member@example.test",
    roles: tuple[str, ...] = ROLES,
):
    cooperative_id, officer, treasurer, member_id, _accounts = await setup_tenant(db, roles=roles)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "INSERT INTO tenant_directory(slug, cooperative_id) VALUES($1, $2)",
        f"paystack-{cooperative_id.hex}",
        cooperative_id,
    )
    if email is not None:
        # ajo_app has no UPDATE grant on members.email (only staff_no), so seed
        # it through the owner connection, as test_consent/test_payroll do.
        owner = await asyncpg.connect(asyncpg_dsn(test_database.owner_url))
        try:
            await owner.execute(
                "SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id)
            )
            await owner.execute(
                "UPDATE members SET email=$1 WHERE cooperative_id=$2 AND id=$3",
                email,
                cooperative_id,
                member_id,
            )
        finally:
            await owner.close()
    users = {}
    rows = await db.fetch(
        "SELECT ur.role, ur.user_id FROM user_roles ur WHERE ur.cooperative_id=$1",
        cooperative_id,
    )
    for row in rows:
        users[row["role"]] = row["user_id"]
    return cooperative_id, users, member_id


def _session(cooperative_id: uuid.UUID, user_id: uuid.UUID, role: str) -> CurrentSession:
    return CurrentSession(
        cooperative_id,
        "collection-test",
        uuid.uuid4(),
        user_id,
        f"{role}@example.test",
        (role,),
        bytes(32),
    )


@pytest.fixture
async def api():
    selected: dict[str, Any] = {"provider": CountingFakeProvider()}
    app = create_app()
    app.dependency_overrides[current_session] = lambda: selected["current"]
    app.dependency_overrides[require_csrf] = lambda: None
    app.dependency_overrides[get_collection_provider] = lambda: selected["provider"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.local"
    ) as client:
        yield client, selected
    app.dependency_overrides.clear()


async def _set_subaccount(client, selected, cooperative_id, users, code="ACCT_unit3"):
    selected["current"] = _session(cooperative_id, users["admin"], "admin")
    response = await client.put(
        "/api/v1/payments/paystack/subaccount", json={"subaccount_code": code}
    )
    assert response.status_code == 200, response.text
    return response


async def _create(
    client,
    selected,
    cooperative_id,
    users,
    member_id,
    role="officer",
    key="collect-1",
    amount=500_000,
):
    selected["current"] = _session(cooperative_id, users[role], role)
    return await client.post(
        "/api/v1/payments/collection-requests",
        json={"member_id": str(member_id), "purpose": "savings", "amount_kobo": amount},
        headers={"Idempotency-Key": key},
    )


async def _count(db, cooperative_id, table):
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    return int(
        await db.fetchval(
            f"SELECT count(*) FROM {table} WHERE cooperative_id=$1",  # noqa: S608
            cooperative_id,
        )
    )


async def test_create_returns_details_and_24h_expiry(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)
    before = datetime.now(UTC)

    response = await _create(client, selected, cooperative_id, users, member_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "open"
    assert body["channel"] == "bank_transfer"
    assert body["expected_amount_kobo"] == 500_000
    assert body["account_number"]
    assert body["bank_name"]
    assert body["reference"].startswith("ajo-")
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert before + timedelta(hours=23, minutes=59) <= expires_at
    assert expires_at <= datetime.now(UTC) + timedelta(hours=24, minutes=1)
    assert await _count(db, cooperative_id, "journal_entries") == 0
    assert await _count(db, cooperative_id, "payments") == 0


@pytest.mark.parametrize("role", ["officer", "treasurer"])
async def test_officer_and_treasurer_may_create(db, api, role, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)
    response = await _create(
        client, selected, cooperative_id, users, member_id, role=role, key=f"collect-{role}"
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("role", ["committee", "auditor", "admin"])
async def test_other_roles_refused_create(db, api, role, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)
    response = await _create(
        client, selected, cooperative_id, users, member_id, role=role, key=f"collect-{role}"
    )
    assert response.status_code == 403, response.text
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_member_role_refused_create(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)
    selected["current"] = _session(cooperative_id, uuid.uuid4(), "member")
    response = await client.post(
        "/api/v1/payments/collection-requests",
        json={"member_id": str(member_id), "purpose": "savings", "amount_kobo": 1000},
        headers={"Idempotency-Key": "collect-member"},
    )
    assert response.status_code == 403, response.text


async def test_provider_failure_leaves_no_active_request(db, api, test_database) -> None:
    client, selected = api
    selected["provider"] = CountingFakeProvider(fail=True)
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)

    response = await _create(client, selected, cooperative_id, users, member_id)

    assert response.status_code in {502, 503}, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    statuses = [
        row["status"]
        for row in await db.fetch(
            "SELECT status FROM payment_collection_requests WHERE cooperative_id=$1",
            cooperative_id,
        )
    ]
    assert "open" not in statuses
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_same_idempotency_key_is_idempotent(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)

    first = await _create(client, selected, cooperative_id, users, member_id)
    second = await _create(client, selected, cooperative_id, users, member_id)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["reference"] == second.json()["reference"]
    assert selected["provider"].calls == 1
    assert await _count(db, cooperative_id, "payment_collection_requests") == 1


async def test_member_without_email_fails_clearly(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database, email=None)
    await _set_subaccount(client, selected, cooperative_id, users)

    response = await _create(client, selected, cooperative_id, users, member_id)

    assert response.status_code == 422, response.text
    assert "Member has no email address; add one first" in response.text
    assert selected["provider"].calls == 0
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_expired_request_reads_as_expired(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users)
    created = await _create(client, selected, cooperative_id, users, member_id)
    request_id = created.json()["id"]
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "UPDATE payment_collection_requests SET expires_at=now() - interval '1 hour' "
        "WHERE cooperative_id=$1 AND id=$2",
        cooperative_id,
        uuid.UUID(request_id),
    )
    selected["current"] = _session(cooperative_id, users["auditor"], "auditor")
    response = await client.get(f"/api/v1/payments/collection-requests/{request_id}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "expired"
    listing = await client.get("/api/v1/payments/collection-requests")
    assert listing.status_code == 200, listing.text
    assert listing.json()[0]["status"] == "expired"


def _webhook_body(reference: str, amount: int, code: str = "ACCT_unit3") -> bytes:
    return json.dumps(
        {
            "event": "charge.success",
            "data": {
                "reference": reference,
                "status": "success",
                "amount": amount,
                "fees": 7_500,
                "channel": "bank_transfer",
                "paid_at": "2026-12-24T10:00:00.000Z",
                "subaccount": {"subaccount_code": code},
            },
        },
        separators=(",", ":"),
    ).encode()


async def _post_webhook(raw_body: bytes) -> httpx.Response:
    signature = hmac.new(SECRET.encode(), raw_body, hashlib.sha512).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="https://test.local"
    ) as client:
        return await client.post(
            "/webhooks/paystack",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-paystack-signature": signature},
        )


async def test_webhook_links_and_marks_paid(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    # Unique code: the session test DB keeps earlier cooperatives, and the
    # webhook resolves the tenant by sub-account code first.
    await _set_subaccount(client, selected, cooperative_id, users, code="ACCT_unit3_paid")
    created = await _create(client, selected, cooperative_id, users, member_id)
    reference = created.json()["reference"]

    response = await _post_webhook(_webhook_body(reference, 500_000, code="ACCT_unit3_paid"))

    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    request = await db.fetchrow(
        "SELECT status, payment_id, paid_amount_kobo FROM payment_collection_requests "
        "WHERE cooperative_id=$1",
        cooperative_id,
    )
    payment = await db.fetchrow(
        "SELECT id, status, ledger_entry_id FROM payments WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert request["status"] == "paid"
    assert request["payment_id"] == payment["id"]
    assert request["paid_amount_kobo"] == 500_000
    assert payment["status"] == "pending"
    assert payment["ledger_entry_id"] is None
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_webhook_underpayment_part_paid_and_pending(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users, code="ACCT_unit3_part")
    created = await _create(client, selected, cooperative_id, users, member_id)
    reference = created.json()["reference"]

    response = await _post_webhook(_webhook_body(reference, 450_000, code="ACCT_unit3_part"))

    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    request = await db.fetchrow(
        "SELECT status, paid_amount_kobo FROM payment_collection_requests WHERE cooperative_id=$1",
        cooperative_id,
    )
    payment = await db.fetchrow(
        "SELECT status, mismatch_reason FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert request["status"] == "part_paid"
    assert request["paid_amount_kobo"] == 450_000
    assert payment["status"] == "pending"
    assert payment["mismatch_reason"]
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_cooperative_a_cannot_read_or_pay_b_request(db, api, test_database) -> None:
    client, selected = api
    coop_a, users_a, member_a = await _seed(db, test_database)
    await _set_subaccount(client, selected, coop_a, users_a, code="ACCT_a")
    created = await _create(client, selected, coop_a, users_a, member_a)
    request_id = created.json()["id"]
    reference = created.json()["reference"]

    coop_b, users_b, _member_b = await _seed(db, test_database)
    await _set_subaccount(client, selected, coop_b, users_b, code="ACCT_b")
    selected["current"] = _session(coop_b, users_b["officer"], "officer")
    read = await client.get(f"/api/v1/payments/collection-requests/{request_id}")
    assert read.status_code == 404, read.text
    listing = await client.get("/api/v1/payments/collection-requests")
    assert listing.json() == []

    # A webhook naming B's sub-account but A's reference must not pay A's request.
    response = await _post_webhook(_webhook_body(reference, 500_000, code="ACCT_b"))
    assert response.status_code == 200, response.text
    assert await _count(db, coop_a, "payments") == 0
    assert await _count(db, coop_b, "payments") == 0
    assert await _count(db, coop_a, "journal_entries") == 0
    assert await _count(db, coop_b, "journal_entries") == 0


async def test_subaccount_endpoint_admin_only_and_audited(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id = await _seed(db, test_database)
    selected["current"] = _session(cooperative_id, users["officer"], "officer")
    refused = await client.put(
        "/api/v1/payments/paystack/subaccount", json={"subaccount_code": "ACCT_nope"}
    )
    assert refused.status_code == 403, refused.text

    await _set_subaccount(client, selected, cooperative_id, users)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    account = await db.fetchrow(
        "SELECT subaccount_code, status FROM payment_provider_accounts "
        "WHERE cooperative_id=$1 AND provider='paystack'",
        cooperative_id,
    )
    assert account["subaccount_code"] == "ACCT_unit3"
    assert account["status"] == "active"
    actions = {
        row["action"]
        for row in await db.fetch(
            "SELECT action FROM audit_logs WHERE cooperative_id=$1", cooperative_id
        )
    }
    assert "payment_provider_account_updated" in actions


class ShorterExpiryProvider(CountingFakeProvider):
    """FakeProvider whose transfer account expires before the request."""

    async def create_collection_channel(self, **kwargs: Any):
        channel = await super().create_collection_channel(**kwargs)
        from dataclasses import replace

        return replace(channel, expires_at=datetime.now(UTC) + timedelta(hours=2))


class FakeTelegramSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send(self, chat_id: str, message: str) -> None:
        self.sent.append((chat_id, message))


async def _link_member_telegram(db, cooperative_id, member_id, chat_id: str) -> None:
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "INSERT INTO member_telegram_links(cooperative_id, member_id, chat_id) VALUES($1,$2,$3)",
        cooperative_id,
        member_id,
        chat_id,
    )


async def _notifications(db, cooperative_id):
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    return await db.fetch(
        "SELECT member_id, recipient_user_id, kind, channel, payload_encrypted "
        "FROM notifications WHERE cooperative_id=$1 ORDER BY created_at",
        cooperative_id,
    )


async def test_provider_shorter_expiry_is_the_only_expiry_shown(db, api, test_database) -> None:
    client, selected = api
    selected["provider"] = ShorterExpiryProvider()
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users, code="ACCT_3d_short")
    before = datetime.now(UTC)

    response = await _create(client, selected, cooperative_id, users, member_id)

    assert response.status_code == 200, response.text
    body = response.json()
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert before + timedelta(hours=1, minutes=59) <= expires_at
    assert expires_at <= datetime.now(UTC) + timedelta(hours=2, minutes=1)
    assert "provider_account_expires_at" not in body
    assert body["member_on_telegram"] is False
    assert await _notifications(db, cooperative_id) == []
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_pay_details_queued_once_to_linked_member_only(db, api, test_database) -> None:
    from app.core.config import Settings
    from app.domains.notifications.outbox import decrypt_payload
    from app.worker.outbox import process_next_notification

    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users, code="ACCT_3d_tg")
    chat_id = f"chat-{cooperative_id.hex}"
    await _link_member_telegram(db, cooperative_id, member_id, chat_id)

    first = await _create(client, selected, cooperative_id, users, member_id)
    second = await _create(client, selected, cooperative_id, users, member_id)

    assert first.status_code == 200, first.text
    assert second.json()["id"] == first.json()["id"]
    assert first.json()["member_on_telegram"] is True
    rows = await _notifications(db, cooperative_id)
    member_rows = [row for row in rows if row["kind"] == "collection_pay_details"]
    assert len(member_rows) == 1
    assert member_rows[0]["member_id"] == member_id
    assert member_rows[0]["recipient_user_id"] is None
    assert member_rows[0]["channel"] == "telegram"
    payload = decrypt_payload(member_rows[0]["payload_encrypted"])
    assert payload["account_number"] == first.json()["account_number"]
    # No staff alert carries the pay details.
    for row in rows:
        if row["recipient_user_id"] is not None:
            staff_payload = decrypt_payload(row["payload_encrypted"])
            assert first.json()["account_number"] not in json.dumps(staff_payload)

    sender = FakeTelegramSender()
    runtime = get_settings()
    worker_settings = Settings(
        app_env=runtime.app_env,
        secret_key=runtime.secret_key,
        encryption_key=runtime.encryption_key,
        public_base_url="https://ajo.example.test",
        telegram_enabled=True,
    )
    for _ in range(20):
        if sender.sent or not await process_next_notification(
            cooperative_id, {"telegram": sender}, worker_settings
        ):
            break
    assert len(sender.sent) == 1
    sent_chat, message = sender.sent[0]
    assert sent_chat == chat_id
    assert "savings" in message.lower()
    assert "5,000" in message
    assert first.json()["bank_name"] in message
    assert first.json()["account_number"] in message
    assert first.json()["account_name"] in message
    assert "officer or treasurer confirms" in message
    assert await _count(db, cooperative_id, "journal_entries") == 0
    assert await _count(db, cooperative_id, "payments") == 0


async def test_member_message_is_cooperative_isolated(db, api, test_database) -> None:
    client, selected = api
    coop_a, users_a, member_a = await _seed(db, test_database)
    await _set_subaccount(client, selected, coop_a, users_a, code="ACCT_3d_a")
    await _link_member_telegram(db, coop_a, member_a, f"chat-a-{coop_a.hex}")
    coop_b, users_b, member_b = await _seed(db, test_database)
    await _set_subaccount(client, selected, coop_b, users_b, code="ACCT_3d_b")

    created_b = await _create(client, selected, coop_b, users_b, member_b)
    assert created_b.status_code == 200, created_b.text
    assert created_b.json()["member_on_telegram"] is False
    assert await _notifications(db, coop_b) == []
    created_a = await _create(client, selected, coop_a, users_a, member_a)
    assert created_a.status_code == 200, created_a.text
    rows_a = await _notifications(db, coop_a)
    assert [row["kind"] for row in rows_a] == ["collection_pay_details"]
    assert rows_a[0]["member_id"] == member_a
    assert await _count(db, coop_a, "journal_entries") == 0
    assert await _count(db, coop_b, "journal_entries") == 0


async def _paid_payment(client, selected, db, test_database, *, code, roles=ROLES):
    """Create a request as the officer, pay it by webhook, return the payment id."""
    cooperative_id, users, member_id = await _seed(db, test_database, roles=roles)
    await _set_subaccount(client, selected, cooperative_id, users, code=code)
    created = await _create(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    reference = created.json()["reference"]
    response = await _post_webhook(_webhook_body(reference, 500_000, code=code))
    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    payment_id = await db.fetchval(
        "SELECT id FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment_id is not None
    return cooperative_id, users, member_id, payment_id


async def _confirm(client, selected, cooperative_id, users, role, payment_id, key):
    selected["current"] = _session(cooperative_id, users[role], role)
    return await client.post(
        f"/api/v1/payments/{payment_id}/confirm",
        json={},
        headers={"Idempotency-Key": key},
    )


async def test_request_creator_cannot_confirm_but_other_staff_can(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3e2_maker"
    )

    refused = await _confirm(
        client, selected, cooperative_id, users, "officer", payment_id, "maker-confirm"
    )
    assert refused.status_code == 409, refused.text
    assert "different user" in refused.text
    assert await _count(db, cooperative_id, "journal_entries") == 0

    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "checker-confirm"
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"


async def test_creator_gets_no_alert_badge_or_actionable_item(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3e2_alerts"
    )

    rows = await _notifications(db, cooperative_id)
    alert_recipients = {
        row["recipient_user_id"] for row in rows if row["kind"] == "payment_confirmation"
    }
    assert users["officer"] not in alert_recipients
    assert users["treasurer"] in alert_recipients

    for role, expected in (("officer", 0), ("treasurer", 1)):
        selected["current"] = _session(cooperative_id, users[role], role)
        summary = await client.get("/api/v1/notifications/summary")
        assert summary.status_code == 200, summary.text
        assert summary.json()["payments"]["awaiting_confirmation"] == expected
        listing = await client.get("/api/v1/payments?action=needed&status=pending")
        assert listing.status_code == 200, listing.text
        ids = [item["id"] for item in listing.json()["items"]]
        assert (str(payment_id) in ids) is bool(expected)
        if expected:
            item = next(i for i in listing.json()["items"] if i["id"] == str(payment_id))
            assert item["no_eligible_confirmer"] is False


async def test_single_staff_cooperative_shows_no_confirmer_warning(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client,
        selected,
        db,
        test_database,
        code="ACCT_3e2_single",
        roles=("officer", "admin"),
    )

    selected["current"] = _session(cooperative_id, users["officer"], "officer")
    listing = await client.get("/api/v1/payments?status=pending")
    assert listing.status_code == 200, listing.text
    item = next(i for i in listing.json()["items"] if i["id"] == str(payment_id))
    assert item["no_eligible_confirmer"] is True
    summary = await client.get("/api/v1/notifications/summary")
    assert summary.json()["payments"]["awaiting_confirmation"] == 0
    rows = await _notifications(db, cooperative_id)
    assert not [row for row in rows if row["kind"] == "payment_confirmation"]


async def test_payment_without_request_is_unchanged(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    selected["current"] = _session(cooperative_id, users["officer"], "officer")
    recorded = await client.post(
        "/api/v1/payments",
        json={
            "member_id": str(member_id),
            "channel": "bank_transfer",
            "purpose": "savings",
            "amount_kobo": 100_000,
            "provider_reference": f"MANUAL-{cooperative_id.hex}",
            "received_on": "2026-12-26",
        },
        headers={"Idempotency-Key": "manual-3e2"},
    )
    assert recorded.status_code == 200, recorded.text
    payment_id = recorded.json()["id"]

    refused = await _confirm(
        client, selected, cooperative_id, users, "officer", payment_id, "manual-self"
    )
    assert refused.status_code == 409, refused.text
    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "manual-other"
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"


async def _payment_detail(client, selected, cooperative_id, users, role, payment_id):
    selected["current"] = _session(cooperative_id, users[role], role)
    response = await client.get(f"/api/v1/payments/{payment_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_staff_created_webhook_detail_flags_and_balanced_confirm(
    db, api, test_database
) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_confirmfix_staff"
    )

    creator = await _payment_detail(client, selected, cooperative_id, users, "officer", payment_id)
    assert creator["can_confirm"] is False
    assert creator["can_reject"] is False
    assert "created the request" in creator["cannot_decide_reason"]

    treasurer = await _payment_detail(
        client, selected, cooperative_id, users, "treasurer", payment_id
    )
    assert treasurer["can_confirm"] is True
    assert treasurer["can_reject"] is True
    assert treasurer["cannot_decide_reason"] is None

    selected["current"] = _session(cooperative_id, users["treasurer"], "treasurer")
    listing = await client.get("/api/v1/payments?status=pending")
    item = next(i for i in listing.json()["items"] if i["id"] == str(payment_id))
    assert item["can_confirm"] is True
    assert item["can_reject"] is True

    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "confirmfix-staff"
    )
    assert confirmed.status_code == 200, confirmed.text
    assert await _count(db, cooperative_id, "journal_entries") == 1
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    totals = await db.fetchrow(
        "SELECT sum(debit_kobo) AS debit, sum(credit_kobo) AS credit "
        "FROM journal_lines WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert totals["debit"] == totals["credit"] == 500_000


async def test_staff_created_webhook_reject_posts_nothing(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_confirmfix_reject"
    )
    selected["current"] = _session(cooperative_id, users["treasurer"], "treasurer")
    rejected = await client.post(
        f"/api/v1/payments/{payment_id}/reject",
        json={"reason": "Amount does not match the cooperative record"},
        headers={"Idempotency-Key": "confirmfix-reject"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_mismatch_webhook_detail_shows_flags_and_reason(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    code = "ACCT_confirmfix_mismatch"
    await _set_subaccount(client, selected, cooperative_id, users, code=code)
    created = await _create(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    response = await _post_webhook(_webhook_body(created.json()["reference"], 450_000, code=code))
    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    payment_id = await db.fetchval(
        "SELECT id FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment_id is not None

    detail = await _payment_detail(client, selected, cooperative_id, users, "treasurer", payment_id)
    assert detail["status"] == "pending"
    assert detail["can_confirm"] is True
    assert detail["can_reject"] is True
    assert detail["mismatch_reason"]
    assert "450000" in detail["mismatch_reason"]


# --- Unit 3f: tell the member what happened to their payment ---


def _member_rows(rows, kind):
    return [row for row in rows if row["kind"] == kind]


async def _deliver_telegram(db, cooperative_id, sender):
    from app.core.config import Settings
    from app.worker.outbox import process_next_notification

    runtime = get_settings()
    worker_settings = Settings(
        app_env=runtime.app_env,
        secret_key=runtime.secret_key,
        encryption_key=runtime.encryption_key,
        public_base_url="https://ajo.example.test",
        telegram_enabled=True,
    )
    for _ in range(30):
        if not await process_next_notification(
            cooperative_id, {"telegram": sender}, worker_settings
        ):
            break
    return sender.sent


async def test_confirm_queues_one_member_message_only(db, api, test_database) -> None:
    from app.domains.notifications.outbox import decrypt_payload

    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    code = "ACCT_3f_confirm"
    await _set_subaccount(client, selected, cooperative_id, users, code=code)
    chat_id = f"chat-3f-confirm-{cooperative_id.hex}"
    await _link_member_telegram(db, cooperative_id, member_id, chat_id)
    created = await _create(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    response = await _post_webhook(_webhook_body(created.json()["reference"], 500_000, code=code))
    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    payment_id = await db.fetchval(
        "SELECT id FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment_id is not None

    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "3f-confirm"
    )
    assert confirmed.status_code == 200, confirmed.text
    # Replay with the same key, then a fresh key: neither queues a duplicate.
    replay = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "3f-confirm"
    )
    assert replay.status_code == 200, replay.text
    again = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "3f-confirm-2"
    )
    assert again.status_code == 409, again.text

    rows = await _notifications(db, cooperative_id)
    member_rows = _member_rows(rows, "member_payment_confirmed")
    assert len(member_rows) == 1
    assert member_rows[0]["member_id"] == member_id
    assert member_rows[0]["recipient_user_id"] is None
    assert member_rows[0]["channel"] == "telegram"
    payload = decrypt_payload(member_rows[0]["payload_encrypted"])
    assert payload["amount_kobo"] == 500_000
    assert payload["purpose"] == "savings"
    # Staff alerts unchanged and carry no amount or purpose.
    staff_rows = [row for row in rows if row["recipient_user_id"] is not None]
    assert {row["recipient_user_id"] for row in staff_rows} == {users["treasurer"]}
    for row in staff_rows:
        staff_payload = json.dumps(decrypt_payload(row["payload_encrypted"]))
        assert "500000" not in staff_payload
        assert "5,000" not in staff_payload
        assert "savings" not in staff_payload

    sender = FakeTelegramSender()
    sent = await _deliver_telegram(db, cooperative_id, sender)
    member_messages = [message for chat, message in sent if chat == chat_id]
    assert (
        "Your payment of ₦5,000.00 for savings has been confirmed and credited." in member_messages
    )
    # No member text went to any other chat.
    for chat, message in sent:
        if chat != chat_id:
            assert "confirmed and credited" not in message


async def test_reject_queues_one_member_message_without_reason(db, api, test_database) -> None:
    from app.domains.notifications.outbox import decrypt_payload

    client, selected = api
    cooperative_id, users, member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3f_reject"
    )
    chat_id = f"chat-3f-reject-{cooperative_id.hex}"
    await _link_member_telegram(db, cooperative_id, member_id, chat_id)

    selected["current"] = _session(cooperative_id, users["treasurer"], "treasurer")
    rejected = await client.post(
        f"/api/v1/payments/{payment_id}/reject",
        json={"reason": "Internal note the member must not see"},
        headers={"Idempotency-Key": "3f-reject"},
    )
    assert rejected.status_code == 200, rejected.text
    replay = await client.post(
        f"/api/v1/payments/{payment_id}/reject",
        json={"reason": "Internal note the member must not see"},
        headers={"Idempotency-Key": "3f-reject"},
    )
    assert replay.status_code == 200, replay.text
    assert await _count(db, cooperative_id, "journal_entries") == 0

    rows = await _notifications(db, cooperative_id)
    member_rows = _member_rows(rows, "member_payment_rejected")
    assert len(member_rows) == 1
    assert member_rows[0]["member_id"] == member_id
    assert member_rows[0]["recipient_user_id"] is None
    payload = decrypt_payload(member_rows[0]["payload_encrypted"])
    assert "Internal note" not in json.dumps(payload)
    assert "amount_kobo" not in payload
    assert "purpose" not in payload

    sender = FakeTelegramSender()
    sent = await _deliver_telegram(db, cooperative_id, sender)
    member_messages = [message for chat, message in sent if chat == chat_id]
    assert member_messages == [
        "Your payment was not accepted. Please contact your cooperative officer."
    ]


@pytest.mark.parametrize(
    ("amount", "code", "shown"),
    [
        (450_000, "ACCT_3f_held_under", "₦4,500.00"),
        (550_000, "ACCT_3f_held_over", "₦5,500.00"),
    ],
)
async def test_mismatch_webhook_queues_one_held_message(
    db, api, test_database, amount, code, shown
) -> None:
    from app.domains.notifications.outbox import decrypt_payload

    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _set_subaccount(client, selected, cooperative_id, users, code=code)
    chat_id = f"chat-3f-held-{cooperative_id.hex}"
    await _link_member_telegram(db, cooperative_id, member_id, chat_id)
    created = await _create(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    body = _webhook_body(created.json()["reference"], amount, code=code)
    response = await _post_webhook(body)
    assert response.status_code == 200, response.text
    # Webhook replay queues no duplicate and creates no second payment.
    replay = await _post_webhook(body)
    assert replay.status_code == 200, replay.text
    assert await _count(db, cooperative_id, "payments") == 1

    rows = await _notifications(db, cooperative_id)
    member_rows = _member_rows(rows, "member_payment_held")
    assert len(member_rows) == 1
    assert member_rows[0]["member_id"] == member_id
    assert member_rows[0]["recipient_user_id"] is None
    payload = decrypt_payload(member_rows[0]["payload_encrypted"])
    assert payload["amount_kobo"] == amount
    assert "expected" not in json.dumps(payload)
    assert "mismatch" not in json.dumps(payload)
    assert "500000" not in json.dumps(payload)

    sender = FakeTelegramSender()
    sent = await _deliver_telegram(db, cooperative_id, sender)
    held = [message for chat, message in sent if chat == chat_id and "being reviewed" in message]
    assert held == [
        f"We received your payment of {shown}. It is being reviewed by your "
        "cooperative. You do not need to pay again."
    ]
    assert "5,000" not in held[0]


async def test_no_linked_chat_queues_nothing_and_decision_succeeds(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, _member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3f_nochat"
    )
    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "3f-nochat"
    )
    assert confirmed.status_code == 200, confirmed.text
    rows = await _notifications(db, cooperative_id)
    assert not [row for row in rows if row["kind"].startswith("member_payment_")]

    # A held (mismatch) payment with no linked chat also queues nothing.
    coop_b, users_b, member_b = await _seed(db, test_database)
    await _set_subaccount(client, selected, coop_b, users_b, code="ACCT_3f_nochat_held")
    created_b = await _create(client, selected, coop_b, users_b, member_b)
    assert created_b.status_code == 200, created_b.text
    response = await _post_webhook(
        _webhook_body(created_b.json()["reference"], 450_000, code="ACCT_3f_nochat_held")
    )
    assert response.status_code == 200, response.text
    rows_b = await _notifications(db, coop_b)
    assert not [row for row in rows_b if row["kind"].startswith("member_payment_")]


async def test_member_feedback_is_cooperative_isolated(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id, payment_id = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3f_iso_a"
    )
    await _link_member_telegram(
        db, cooperative_id, member_id, f"chat-3f-iso-a-{cooperative_id.hex}"
    )
    coop_b, users_b, member_b, _payment_b = await _paid_payment(
        client, selected, db, test_database, code="ACCT_3f_iso_b"
    )
    await _link_member_telegram(db, coop_b, member_b, f"chat-3f-iso-b-{coop_b.hex}")

    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", payment_id, "3f-iso"
    )
    assert confirmed.status_code == 200, confirmed.text

    rows_a = await _notifications(db, cooperative_id)
    assert len(_member_rows(rows_a, "member_payment_confirmed")) == 1
    rows_b = await _notifications(db, coop_b)
    assert not [row for row in rows_b if row["kind"].startswith("member_payment_")]
    # Staff alerts in B are unchanged: treasurer alerted, creator excluded.
    assert {
        row["recipient_user_id"] for row in rows_b if row["kind"] == "payment_confirmation"
    } == {users_b["treasurer"]}


async def test_manual_payment_decision_queues_no_member_message(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    await _link_member_telegram(
        db, cooperative_id, member_id, f"chat-3f-manual-{cooperative_id.hex}"
    )
    selected["current"] = _session(cooperative_id, users["officer"], "officer")
    recorded = await client.post(
        "/api/v1/payments",
        json={
            "member_id": str(member_id),
            "channel": "bank_transfer",
            "purpose": "savings",
            "amount_kobo": 100_000,
            "provider_reference": f"MANUAL-3F-{cooperative_id.hex}",
            "received_on": "2026-12-28",
        },
        headers={"Idempotency-Key": "manual-3f"},
    )
    assert recorded.status_code == 200, recorded.text
    confirmed = await _confirm(
        client, selected, cooperative_id, users, "treasurer", recorded.json()["id"], "3f-manual"
    )
    assert confirmed.status_code == 200, confirmed.text
    rows = await _notifications(db, cooperative_id)
    assert not [row for row in rows if row["kind"].startswith("member_payment_")]
