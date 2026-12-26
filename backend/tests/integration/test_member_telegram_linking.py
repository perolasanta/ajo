"""Member Telegram linking (unit 3e-1) through HTTP, real DB, ajo_app role."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from app.api import telegram as telegram_api
from app.api.auth import current_session, require_csrf
from app.api.payments import get_collection_provider
from app.core.config import get_settings
from app.core.db import asyncpg_dsn, dispose_engine
from app.domains.auth.service import CurrentSession
from app.domains.payments.providers import FakeProvider
from app.main import create_app
from tests.integration.test_members import setup_tenant

pytestmark = pytest.mark.db

ROLES = ("officer", "treasurer", "admin", "auditor", "committee")
WEBHOOK_SECRET = "test-webhook-secret"  # noqa: S105 - test fixture value


@pytest.fixture(autouse=True)
async def linking_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TELEGRAM_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "ajoappbot")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-bot-token")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "sk_test_linking")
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


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch):
    selected: dict[str, Any] = {"replies": []}

    async def fake_reply(bot_token: str, chat_id: str | int, message: str) -> None:
        selected["replies"].append((str(chat_id), message))

    monkeypatch.setattr(telegram_api, "_reply", fake_reply)
    app = create_app()
    app.dependency_overrides[current_session] = lambda: selected["current"]
    app.dependency_overrides[require_csrf] = lambda: None
    app.dependency_overrides[get_collection_provider] = lambda: FakeProvider(
        provider_code="paystack"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.local"
    ) as client:
        yield client, selected
    app.dependency_overrides.clear()


async def _seed(db: asyncpg.Connection):
    cooperative_id, _officer, _treasurer, member_id, _accounts = await setup_tenant(db, roles=ROLES)
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        "INSERT INTO tenant_directory(slug, cooperative_id) VALUES($1, $2)",
        f"member-telegram-{cooperative_id.hex}",
        cooperative_id,
    )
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
        "member-telegram-test",
        uuid.uuid4(),
        user_id,
        f"{role}@example.test",
        (role,),
        bytes(32),
    )


def _as(selected, cooperative_id, users, role: str) -> None:
    selected["current"] = _session(cooperative_id, users[role], role)


async def _create_code(client, selected, cooperative_id, users, member_id, role="officer"):
    _as(selected, cooperative_id, users, role)
    return await client.post(f"/api/v1/members/{member_id}/telegram/link-token")


async def _start(client, code: str, chat_id: str):
    return await client.post(
        "/webhooks/telegram",
        json={
            "message": {
                "chat": {"id": chat_id, "type": "private"},
                "text": f"/start {code}",
            }
        },
        headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
    )


async def _status(client, selected, cooperative_id, users, member_id, role="officer"):
    _as(selected, cooperative_id, users, role)
    return await client.get(f"/api/v1/members/{member_id}/telegram")


async def _audit_actions(db, cooperative_id) -> list[str]:
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    rows = await db.fetch(
        "SELECT action FROM audit_logs WHERE cooperative_id=$1 ORDER BY created_at, id",
        cooperative_id,
    )
    return [row["action"] for row in rows]


async def test_create_use_and_burn_code(db, api) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    chat_id = f"chat-{cooperative_id.hex}"

    before = await _status(client, selected, cooperative_id, users, member_id)
    assert before.status_code == 200, before.text
    assert before.json() == {"linked": False}

    created = await _create_code(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    code = created.json()["code"]
    assert created.json()["expires_in_seconds"] == 24 * 60 * 60

    started = await _start(client, code, chat_id)
    assert started.status_code == 200, started.text
    assert selected["replies"][-1][0] == chat_id
    assert "Connected" in selected["replies"][-1][1]

    after = await _status(client, selected, cooperative_id, users, member_id)
    assert after.json() == {"linked": True}
    assert chat_id not in after.text

    actions = await _audit_actions(db, cooperative_id)
    assert "member_telegram_link_created" in actions
    assert "member_telegram_linked" in actions
    summaries = await db.fetchval(
        "SELECT string_agg(summary::text, ' ') FROM audit_logs WHERE cooperative_id=$1",
        cooperative_id,
    )
    assert code not in (summaries or "")

    # The code is burned: a second chat cannot reuse it.
    reused = await _start(client, code, f"other-{cooperative_id.hex}")
    assert reused.status_code == 200, reused.text
    assert "Unable" in selected["replies"][-1][1]


async def test_expired_code_refused(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    created = await _create_code(client, selected, cooperative_id, users, member_id)
    assert created.status_code == 200, created.text
    # ajo_app has no UPDATE grant to backdate expiry in the staff pattern either;
    # expire it through the owner connection.
    owner = await asyncpg.connect(asyncpg_dsn(test_database.owner_url))
    try:
        await owner.execute(
            "SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id)
        )
        await owner.execute(
            "UPDATE member_telegram_link_tokens SET expires_at = now() - interval '1 minute' "
            "WHERE cooperative_id=$1 AND member_id=$2",
            cooperative_id,
            member_id,
        )
    finally:
        await owner.close()

    await _start(client, created.json()["code"], f"chat-{cooperative_id.hex}")

    assert "Unable" in selected["replies"][-1][1]
    status = await _status(client, selected, cooperative_id, users, member_id)
    assert status.json() == {"linked": False}


@pytest.mark.parametrize("role", ["committee", "auditor", "admin", "member"])
async def test_roles_refused_to_create(db, api, role: str) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    if role == "member":
        selected["current"] = _session(cooperative_id, uuid.uuid4(), "member")
        response = await client.post(f"/api/v1/members/{member_id}/telegram/link-token")
    else:
        response = await _create_code(client, selected, cooperative_id, users, member_id, role=role)
    assert response.status_code == 403, response.text


@pytest.mark.parametrize("role", ["officer", "treasurer"])
async def test_officer_and_treasurer_may_create(db, api, role: str) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    response = await _create_code(client, selected, cooperative_id, users, member_id, role=role)
    assert response.status_code == 200, response.text
    assert response.json()["code"]


async def test_already_linked_refused_and_unlink(db, api) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    created = await _create_code(client, selected, cooperative_id, users, member_id)
    await _start(client, created.json()["code"], f"chat-{cooperative_id.hex}")

    again = await _create_code(client, selected, cooperative_id, users, member_id)
    assert again.status_code == 409, again.text

    _as(selected, cooperative_id, users, "treasurer")
    unlinked = await client.delete(f"/api/v1/members/{member_id}/telegram")
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json() == {"linked": False}
    status = await _status(client, selected, cooperative_id, users, member_id)
    assert status.json() == {"linked": False}
    assert "member_telegram_unlinked" in await _audit_actions(db, cooperative_id)


async def test_wrong_cooperative_refused(db, api) -> None:
    client, selected = api
    coop_a, users_a, member_a = await _seed(db)
    coop_b, users_b, _member_b = await _seed(db)

    # Officer of B cannot create a code for, or read the status of, A's member.
    response = await _create_code(client, selected, coop_b, users_b, member_a)
    assert response.status_code == 404, response.text
    status = await _status(client, selected, coop_b, users_b, member_a)
    assert status.status_code == 404, status.text

    created = await _create_code(client, selected, coop_a, users_a, member_a)
    assert created.status_code == 200, created.text


async def test_chat_cannot_link_two_members(db, api) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    chat_id = f"chat-{cooperative_id.hex}"
    created = await _create_code(client, selected, cooperative_id, users, member_id)
    await _start(client, created.json()["code"], chat_id)
    assert "Connected" in selected["replies"][-1][1]

    second_member = uuid.uuid4()
    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    await db.execute(
        """INSERT INTO members(id,cooperative_id,member_no,full_name,phone_e164,status)
           VALUES($1,$2,'M-2','Second Member','+2348000000001','applicant')""",
        second_member,
        cooperative_id,
    )
    second = await _create_code(client, selected, cooperative_id, users, second_member)
    assert second.status_code == 200, second.text
    await _start(client, second.json()["code"], chat_id)
    assert "Unable" in selected["replies"][-1][1]
    status = await _status(client, selected, cooperative_id, users, second_member)
    assert status.json() == {"linked": False}


async def test_staff_linking_unchanged(db, api) -> None:
    client, selected = api
    cooperative_id, users, _member_id = await _seed(db)
    chat_id = f"staff-{cooperative_id.hex}"
    _as(selected, cooperative_id, users, "officer")
    created = await client.post("/api/v1/me/telegram/link-token")
    assert created.status_code == 200, created.text
    deep_link = created.json()["deep_link"]
    code = deep_link.rsplit("start=", 1)[1]

    await _start(client, code, chat_id)

    assert selected["replies"][-1] == (
        chat_id,
        "Connected. You will get action alerts here.",
    )
    _as(selected, cooperative_id, users, "officer")
    status = await client.get("/api/v1/me/telegram")
    assert status.json() == {"linked": True}
    assert "telegram_linked" in await _audit_actions(db, cooperative_id)


async def test_linked_member_now_gets_collection_pay_details(db, api, test_database) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    owner = await asyncpg.connect(asyncpg_dsn(test_database.owner_url))
    try:
        await owner.execute(
            "SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id)
        )
        await owner.execute(
            "UPDATE members SET email=$1 WHERE cooperative_id=$2 AND id=$3",
            "member@example.test",
            cooperative_id,
            member_id,
        )
    finally:
        await owner.close()

    created = await _create_code(client, selected, cooperative_id, users, member_id)
    await _start(client, created.json()["code"], f"chat-{cooperative_id.hex}")
    assert "Connected" in selected["replies"][-1][1]

    _as(selected, cooperative_id, users, "admin")
    subaccount = await client.put(
        "/api/v1/payments/paystack/subaccount",
        json={"subaccount_code": f"ACCT_3e1_{cooperative_id.hex[:8]}"},
    )
    assert subaccount.status_code == 200, subaccount.text
    _as(selected, cooperative_id, users, "officer")
    collection = await client.post(
        "/api/v1/payments/collection-requests",
        json={"member_id": str(member_id), "purpose": "savings", "amount_kobo": 500_000},
        headers={"Idempotency-Key": f"collect-3e1-{cooperative_id.hex}"},
    )
    assert collection.status_code == 200, collection.text
    assert collection.json()["member_on_telegram"] is True

    await db.execute("SELECT set_config('app.cooperative_id', $1, false)", str(cooperative_id))
    rows = await db.fetch(
        "SELECT member_id, recipient_user_id, kind, channel FROM notifications "
        "WHERE cooperative_id=$1 AND kind='collection_pay_details'",
        cooperative_id,
    )
    assert len(rows) == 1
    assert rows[0]["member_id"] == member_id
    assert rows[0]["recipient_user_id"] is None
    assert rows[0]["channel"] == "telegram"


async def test_deep_link_returned_when_bot_username_configured(db, api) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)

    created = await _create_code(client, selected, cooperative_id, users, member_id)

    assert created.status_code == 200, created.text
    body = created.json()
    assert body["deep_link"] == f"https://t.me/ajoappbot?start={body['code']}"
    assert body["expires_in_seconds"] == 24 * 60 * 60


async def test_deep_link_absent_when_bot_username_not_configured(db, api, monkeypatch) -> None:
    client, selected = api
    cooperative_id, users, member_id = await _seed(db)
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "")
    get_settings.cache_clear()
    try:
        created = await _create_code(client, selected, cooperative_id, users, member_id)
    finally:
        get_settings.cache_clear()

    assert created.status_code == 200, created.text
    body = created.json()
    assert body["code"]
    assert "deep_link" not in body
