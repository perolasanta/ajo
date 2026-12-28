"""Unit 3e-3: member starts a payment from Telegram, real DB, FakeProvider."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from app.api import telegram as telegram_api
from app.api.auth import current_session, require_csrf
from app.core.config import get_settings
from app.core.db import asyncpg_dsn, dispose_engine
from app.domains.auth.service import CurrentSession
from app.domains.payments.providers import FakeProvider, ProviderDownError
from app.main import create_app
from tests.integration.test_members import setup_tenant

pytestmark = pytest.mark.db

ROLES = ("officer", "treasurer", "admin", "auditor", "committee")
WEBHOOK_SECRET = "telegram-webhook-secret-3e3"
PAYSTACK_SECRET = "sk_test_3e3"


@pytest.fixture(autouse=True)
async def bot_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TELEGRAM_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "ajoappbot")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-bot-token")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", PAYSTACK_SECRET)
    monkeypatch.setenv("EMAIL_ENABLED", "false")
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
            raise ProviderDownError("Paystack is unavailable: secret detail")
        return await super().create_collection_channel(**kwargs)


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch):
    selected: dict[str, Any] = {"replies": [], "provider": CountingFakeProvider()}

    async def fake_reply(bot_token: str, chat_id: str | int, message: str) -> None:
        selected["replies"].append((str(chat_id), message))

    monkeypatch.setattr(telegram_api, "_reply", fake_reply)
    app = create_app()
    app.dependency_overrides[current_session] = lambda: selected["current"]
    app.dependency_overrides[require_csrf] = lambda: None
    app.dependency_overrides[telegram_api.get_bot_collection_provider] = lambda: selected[
        "provider"
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.local"
    ) as client:
        yield client, selected
    app.dependency_overrides.clear()


async def _seed(db, test_database, *, email: str | None = "member@example.test"):
    cooperative_id, _officer, _treasurer, member_id, _accounts = await setup_tenant(db, roles=ROLES)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "INSERT INTO tenant_directory(slug, cooperative_id) VALUES($1, $2)",
        f"member-pay-{cooperative_id.hex}",
        cooperative_id,
    )
    if email is not None:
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
        "member-pay-test",
        uuid.uuid4(),
        user_id,
        f"{role}@example.test",
        (role,),
        bytes(32),
    )


async def _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id):
    """Sub-account (unique code) + member Telegram link row."""
    code = f"ACCT_3e3_{cooperative_id.hex[:12]}"
    selected["current"] = _session(cooperative_id, users["admin"], "admin")
    response = await client.put(
        "/api/v1/payments/paystack/subaccount", json={"subaccount_code": code}
    )
    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "INSERT INTO member_telegram_links(cooperative_id, member_id, chat_id) VALUES($1,$2,$3)",
        cooperative_id,
        member_id,
        chat_id,
    )
    return code


async def _send(client, chat_id: str, text_value: str, update_id: int):
    return await client.post(
        "/webhooks/telegram",
        json={
            "update_id": update_id,
            "message": {"chat": {"id": chat_id, "type": "private"}, "text": text_value},
        },
        headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
    )


def _replies(selected, chat_id: str) -> list[str]:
    return [message for chat, message in selected["replies"] if chat == chat_id]


async def _count(db, cooperative_id, table: str) -> int:
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    return int(
        await db.fetchval(
            f"SELECT count(*) FROM {table} WHERE cooperative_id=$1",  # noqa: S608
            cooperative_id,
        )
    )


async def _flow(client, chat_id: str, *, amount: str = "1,000.50", start_id: int = 100):
    await _send(client, chat_id, "/pay", start_id)
    await _send(client, chat_id, "1", start_id + 1)  # savings
    await _send(client, chat_id, amount, start_id + 2)
    return await _send(client, chat_id, "yes", start_id + 3)


async def test_full_flow_creates_one_request_and_reply(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"chat-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    response = await _flow(client, chat_id)
    assert response.status_code == 200, response.text

    replies = _replies(selected, chat_id)
    assert "Savings" in replies[0]
    assert any("Pay" in r and "1,000.50" in r and "Savings" in r for r in replies)
    final = replies[-1]
    assert "Fake Bank" in final
    assert "0000000000" in final
    assert "Fake Cooperative" in final
    assert "1,000.50" in final
    assert "credited after an officer or treasurer confirms" in final

    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    request = await db.fetchrow(
        "SELECT member_id, purpose, expected_amount_kobo, status, created_by, expires_at "
        "FROM payment_collection_requests WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert request["member_id"] == member_id
    assert request["purpose"] == "savings"
    assert request["expected_amount_kobo"] == 100_050
    assert request["status"] == "open"
    assert request["created_by"] is None
    assert selected["provider"].calls == 1
    assert await _count(db, cooperative_id, "journal_entries") == 0
    assert await _count(db, cooperative_id, "payments") == 0


async def test_unlinked_chat_refused(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, _users, _member_id = await _seed(db, test_database)
    chat_id = f"unlinked-{cooperative_id.hex[:8]}"

    await _send(client, chat_id, "/pay", 200)

    replies = _replies(selected, chat_id)
    assert len(replies) == 1
    assert "link your Telegram" in replies[0]
    assert selected["provider"].calls == 0
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_missing_email_refused_no_provider_call(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database, email=None)
    chat_id = f"noemail-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _send(client, chat_id, "/pay", 300)

    replies = _replies(selected, chat_id)
    assert replies == ["Your email is missing. Ask your officer to add it."]
    assert selected["provider"].calls == 0
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_amount_parsing_invalid_asks_again(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"amount-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _send(client, chat_id, "/pay", 400)
    await _send(client, chat_id, "savings", 401)
    await _send(client, chat_id, "abc", 402)
    await _send(client, chat_id, "10.999", 403)
    replies = _replies(selected, chat_id)
    assert sum("valid amount" in r for r in replies) == 2
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0

    await _send(client, chat_id, "250", 404)
    await _send(client, chat_id, "no", 405)
    assert "cancelled" in _replies(selected, chat_id)[-1].lower()
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0
    assert selected["provider"].calls == 0


async def test_minimum_and_maximum(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"limits-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _send(client, chat_id, "/pay", 500)
    await _send(client, chat_id, "2", 501)  # shares
    await _send(client, chat_id, "50", 502)  # below 100 naira minimum
    await _send(client, chat_id, "5,000,001", 503)  # above maximum
    replies = _replies(selected, chat_id)
    assert any("minimum" in r.lower() and "100" in r for r in replies)
    assert any("maximum" in r.lower() and "5,000,000" in r for r in replies)
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_open_and_daily_limits(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"openlimit-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    for index in range(3):
        await _flow(client, chat_id, amount="200", start_id=600 + index * 10)
    assert await _count(db, cooperative_id, "payment_collection_requests") == 3

    await _send(client, chat_id, "/pay", 700)
    assert "3 open" in _replies(selected, chat_id)[-1]
    assert await _count(db, cooperative_id, "payment_collection_requests") == 3


async def test_duplicate_update_id_creates_one_request(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"dup-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _flow(client, chat_id, amount="300", start_id=800)
    # Replay the exact "yes" update.
    await _send(client, chat_id, "yes", 803)

    assert await _count(db, cooperative_id, "payment_collection_requests") == 1
    assert selected["provider"].calls == 1


async def test_draft_expiry(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"expiry-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _send(client, chat_id, "/pay", 900)
    await _send(client, chat_id, "1", 901)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "UPDATE member_telegram_pay_drafts SET expires_at = now() - interval '1 minute' "
        "WHERE cooperative_id=$1",
        cooperative_id,
    )
    await _send(client, chat_id, "500", 902)

    assert "expired" in _replies(selected, chat_id)[-1].lower()
    assert await _count(db, cooperative_id, "payment_collection_requests") == 0


async def test_provider_error_safe_message(db, api, test_database) -> None:
    client, selected = api
    selected["provider"] = CountingFakeProvider(fail=True)
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"provfail-{cooperative_id.hex[:8]}"
    await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)

    await _flow(client, chat_id, amount="400", start_id=1000)

    final = _replies(selected, chat_id)[-1]
    assert "try again" in final.lower()
    assert "secret detail" not in final
    assert PAYSTACK_SECRET not in final
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    status = await db.fetchval(
        "SELECT status FROM payment_collection_requests WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert status == "failed"


async def test_webhook_payment_actionable_for_all_staff(
    db, api, test_database, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Staff alerts are only queued on an enabled channel: with email off and
    # no staff Telegram links, eligibility is right but no rows are written.
    # Enable email like the other webhook alert tests so recipients exist.
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    get_settings.cache_clear()
    client, selected = api
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"actionable-{cooperative_id.hex[:8]}"
    code = await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)
    await _flow(client, chat_id, amount="500", start_id=1100)

    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    reference = await db.fetchval(
        "SELECT reference FROM payment_collection_requests WHERE cooperative_id=$1",
        cooperative_id,
    )
    raw_body = json.dumps(
        {
            "event": "charge.success",
            "data": {
                "reference": reference,
                "status": "success",
                "amount": 50_000,
                "fees": 500,
                "channel": "bank_transfer",
                "paid_at": "2026-12-28T10:00:00.000Z",
                "subaccount": {"subaccount_code": code},
            },
        },
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(PAYSTACK_SECRET.encode(), raw_body, hashlib.sha512).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="https://test.local"
    ) as webhook_client:
        response = await webhook_client.post(
            "/webhooks/paystack",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-paystack-signature": signature},
        )
    assert response.status_code == 200, response.text

    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    payment_id = await db.fetchval(
        "SELECT id FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment_id is not None
    recipients = {
        row["recipient_user_id"]
        for row in await db.fetch(
            "SELECT recipient_user_id, kind FROM notifications WHERE cooperative_id=$1",
            cooperative_id,
        )
        if row["kind"] == "payment_confirmation"
    }
    # No staff creator, so nobody is excluded: both officer and treasurer alerted.
    assert users["officer"] in recipients
    assert users["treasurer"] in recipients

    for role in ("officer", "treasurer"):
        selected["current"] = _session(cooperative_id, users[role], role)
        summary = await client.get("/api/v1/notifications/summary")
        assert summary.json()["payments"]["awaiting_confirmation"] == 1
        listing = await client.get("/api/v1/payments?action=needed&status=pending")
        assert str(payment_id) in [item["id"] for item in listing.json()["items"]]

    # The member can never confirm: a member-role session is refused.
    selected["current"] = _session(cooperative_id, uuid.uuid4(), "member")
    refused = await client.post(
        f"/api/v1/payments/{payment_id}/confirm",
        json={},
        headers={"Idempotency-Key": "member-confirm-3e3"},
    )
    assert refused.status_code == 403, refused.text
    assert await _count(db, cooperative_id, "journal_entries") == 0


async def test_cooperative_isolation(db, api, test_database) -> None:
    client, selected = api
    coop_a, users_a, member_a = await _seed(db, test_database)
    coop_b, users_b, member_b = await _seed(db, test_database)
    chat_a = f"iso-a-{coop_a.hex[:8]}"
    chat_b = f"iso-b-{coop_b.hex[:8]}"
    await _setup_bot_member(client, selected, db, coop_a, users_a, member_a, chat_a)
    await _setup_bot_member(client, selected, db, coop_b, users_b, member_b, chat_b)

    await _flow(client, chat_a, amount="600", start_id=1200)

    assert await _count(db, coop_a, "payment_collection_requests") == 1
    assert await _count(db, coop_b, "payment_collection_requests") == 0
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(coop_a))
    row = await db.fetchrow(
        "SELECT member_id FROM payment_collection_requests WHERE cooperative_id=$1", coop_a
    )
    assert row["member_id"] == member_a


async def _member_started_payment(client, selected, db, test_database, *, start_id):
    cooperative_id, users, member_id = await _seed(db, test_database)
    chat_id = f"confirmfix-{cooperative_id.hex[:8]}"
    code = await _setup_bot_member(client, selected, db, cooperative_id, users, member_id, chat_id)
    await _flow(client, chat_id, amount="500", start_id=start_id)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    reference = await db.fetchval(
        "SELECT reference FROM payment_collection_requests WHERE cooperative_id=$1",
        cooperative_id,
    )
    raw_body = json.dumps(
        {
            "event": "charge.success",
            "data": {
                "reference": reference,
                "status": "success",
                "amount": 50_000,
                "fees": 500,
                "channel": "bank_transfer",
                "paid_at": "2026-12-28T10:00:00.000Z",
                "subaccount": {"subaccount_code": code},
            },
        },
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(PAYSTACK_SECRET.encode(), raw_body, hashlib.sha512).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="https://test.local"
    ) as webhook_client:
        response = await webhook_client.post(
            "/webhooks/paystack",
            content=raw_body,
            headers={"Content-Type": "application/json", "x-paystack-signature": signature},
        )
    assert response.status_code == 200, response.text
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    payment_id = await db.fetchval(
        "SELECT id FROM payments WHERE cooperative_id=$1", cooperative_id
    )
    assert payment_id is not None
    return cooperative_id, users, payment_id


async def test_member_started_detail_flags_confirm_balanced(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, payment_id = await _member_started_payment(
        client, selected, db, test_database, start_id=2100
    )

    for role in ("officer", "treasurer"):
        selected["current"] = _session(cooperative_id, users[role], role)
        detail = await client.get(f"/api/v1/payments/{payment_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["can_confirm"] is True
        assert detail.json()["can_reject"] is True
        assert detail.json()["cannot_decide_reason"] is None
        listing = await client.get("/api/v1/payments?status=pending")
        item = next(i for i in listing.json()["items"] if i["id"] == str(payment_id))
        assert item["can_confirm"] is True
        assert item["can_reject"] is True

    selected["current"] = _session(cooperative_id, uuid.uuid4(), "member")
    refused = await client.post(
        f"/api/v1/payments/{payment_id}/confirm",
        json={},
        headers={"Idempotency-Key": "confirmfix-member"},
    )
    assert refused.status_code == 403, refused.text

    selected["current"] = _session(cooperative_id, users["officer"], "officer")
    confirmed = await client.post(
        f"/api/v1/payments/{payment_id}/confirm",
        json={},
        headers={"Idempotency-Key": "confirmfix-officer"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert await _count(db, cooperative_id, "journal_entries") == 1
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    totals = await db.fetchrow(
        "SELECT sum(debit_kobo) AS debit, sum(credit_kobo) AS credit "
        "FROM journal_lines WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert totals["debit"] == totals["credit"] == 50_000


async def test_member_started_reject_posts_nothing(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, payment_id = await _member_started_payment(
        client, selected, db, test_database, start_id=2200
    )
    selected["current"] = _session(cooperative_id, users["treasurer"], "treasurer")
    rejected = await client.post(
        f"/api/v1/payments/{payment_id}/reject",
        json={"reason": "Duplicate transfer"},
        headers={"Idempotency-Key": "confirmfix-reject"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert await _count(db, cooperative_id, "journal_entries") == 0
