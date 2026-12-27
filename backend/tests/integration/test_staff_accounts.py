from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pyotp
import pytest

from app.core.db import asyncpg_dsn, dispose_engine
from app.core.security import hash_password
from app.domains.auth import service as auth_service
from tests.conftest import create_tenant

pytestmark = pytest.mark.db
PASSWORD = "Correct-password!290"
NEW_PASSWORD = "A-better-password!291"


@pytest.fixture(autouse=True)
async def reset_engine():
    await dispose_engine()
    yield
    await dispose_engine()


async def _seed(test_database: Any, roles: tuple[str, ...], prefix: str) -> dict[str, Any]:
    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        seed = await create_tenant(
            conn,
            name="Staff accounts test",
            slug_prefix=prefix,
            roles=roles,
            password_hash=hash_password(PASSWORD),
        )
        slug = f"{prefix}-{seed.cooperative_id.hex}"
        await conn.execute(
            "INSERT INTO tenant_directory (slug, cooperative_id) VALUES ($1, $2)",
            slug,
            seed.cooperative_id,
        )
        emails = {}
        for user_id in seed.user_ids:
            emails[user_id] = await conn.fetchval(
                "SELECT email FROM users WHERE cooperative_id=$1 AND id=$2",
                seed.cooperative_id,
                user_id,
            )
    finally:
        await conn.close()
    return {
        "cooperative_id": seed.cooperative_id,
        "slug": slug,
        "user_ids": seed.user_ids,
        "emails": emails,
    }


async def _login_cookie(
    slug: str, email: str, password: str = PASSWORD, secret: str | None = None
) -> tuple[Any, str | None]:
    result = await auth_service.login(
        slug=slug,
        email=email,
        password=password,
        totp_code=pyotp.TOTP(secret).now() if secret else None,
        recovery_code=None,
        ip="127.0.0.1",
        user_agent="test",
    )
    return result, result.session_cookie


async def _enrolled_cookie(slug: str, email: str) -> tuple[str, str]:
    """Log in and complete MFA enrollment; return (cookie, totp secret)."""
    result, cookie = await _login_cookie(slug, email)
    assert cookie is not None, result.data
    secret = str(result.data["provisioning_uri"]).split("secret=")[1].split("&")[0]
    _codes, current = await auth_service.complete_mfa_enrollment(
        cookie, pyotp.TOTP(secret).now(), "127.0.0.1"
    )
    assert current is not None
    return cookie, secret


def _client(cookie: str | None = None) -> httpx.AsyncClient:
    from app.main import create_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="https://testserver"
    )
    if cookie:
        client.cookies.set("ajo_session", cookie, path="/api/v1")
    return client


async def _post(cookie: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
    async with _client(cookie) as client:
        csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]
        return await client.post(f"/api/v1{path}", headers={"X-CSRF-Token": csrf}, json=body or {})


async def _get(cookie: str, path: str) -> httpx.Response:
    async with _client(cookie) as client:
        return await client.get(f"/api/v1{path}")


async def test_admin_creates_staff_no_role_temp_password_forced_change_then_proposal(
    test_database: Any, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(test_database, ("admin", "admin"), "staff-create")
    admin_id, admin2_id = seed["user_ids"]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    email = f"new-{uuid.uuid4().hex}@example.test"

    created = await _post(
        admin_cookie, "/staff", {"full_name": "New Person", "email": email.upper()}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    temporary = body["temporary_password"]
    assert body["email"] == email
    assert body["full_name"] == "New Person"
    assert len(temporary) >= 16
    assert temporary not in caplog.text

    duplicate = await _post(admin_cookie, "/staff", {"full_name": "Copy", "email": email})
    assert duplicate.status_code == 409

    # Temporary password works at login; session is restricted to password change.
    login, cookie = await _login_cookie(seed["slug"], email, temporary)
    assert cookie is not None, login.data
    assert login.data["must_change_password"] is True
    assert login.data["roles"] == []
    me = await _get(cookie, "/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True
    assert me.json()["roles"] == []
    blocked = await _get(cookie, "/members")
    assert blocked.status_code == 403
    assert "Password change required" in blocked.text

    same = await _post(
        cookie,
        "/me/password",
        {"current_password": temporary, "new_password": temporary},
    )
    assert same.status_code == 422
    changed = await _post(
        cookie,
        "/me/password",
        {"current_password": temporary, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    me_after = await _get(cookie, "/auth/me")
    assert me_after.json()["must_change_password"] is False

    # No role yet: cannot sign in to act until a proposal is approved by another admin.
    no_role_login, _ = await _login_cookie(seed["slug"], email, NEW_PASSWORD)
    assert no_role_login.data.get("error") == "invalid_credentials"

    proposal = await _post(
        admin_cookie,
        "/auth/role-change-proposals",
        {
            "target_user_id": body["user_id"],
            "role": "officer",
            "action": "add",
            "reason": "New officer",
        },
    )
    assert proposal.status_code == 200, proposal.text
    admin2_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin2_id])
    approved = await _post(
        admin2_cookie,
        f"/auth/role-change-proposals/{proposal.json()['proposal_id']}/approve",
    )
    assert approved.status_code == 200, approved.text

    role_login, _ = await _login_cookie(seed["slug"], email, NEW_PASSWORD)
    assert role_login.data.get("mfa_enrollment_required") is True

    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.cooperative_id',$1,true)", str(seed["cooperative_id"])
            )
            summary = await conn.fetchval(
                "SELECT summary::text FROM audit_logs WHERE cooperative_id=$1 "
                "AND action='staff_created' ORDER BY created_at DESC LIMIT 1",
                seed["cooperative_id"],
            )
    finally:
        await conn.close()
    assert summary is not None
    assert temporary not in str(summary)
    assert body["user_id"] in str(summary)


@pytest.mark.parametrize("role", ["officer", "treasurer", "committee", "auditor"])
async def test_non_admin_cannot_create_or_reset(test_database: Any, role: str) -> None:
    seed = await _seed(test_database, ("admin", role), f"staff-{role}")
    admin_id, actor_id = seed["user_ids"]
    cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][actor_id])
    created = await _post(
        cookie,
        "/staff",
        {
            "full_name": "Nope",
            "email": f"nope-{uuid.uuid4().hex}@example.test",
            "requested_role": "officer",
        },
    )
    assert created.status_code == 403
    reset = await _post(cookie, f"/staff/{admin_id}/reset-password")
    assert reset.status_code == 403


async def test_admin_resets_password_revokes_sessions_and_forces_change(
    test_database: Any, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(test_database, ("admin", "admin", "officer"), "staff-reset")
    admin_id, admin2_id, officer_id = seed["user_ids"]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    officer_cookie, officer_secret = await _enrolled_cookie(
        seed["slug"], seed["emails"][officer_id]
    )
    assert (await _get(officer_cookie, "/auth/me")).status_code == 200

    # Self and admin targets are refused.
    assert (await _post(admin_cookie, f"/staff/{admin_id}/reset-password")).status_code == 409
    assert (await _post(admin_cookie, f"/staff/{admin2_id}/reset-password")).status_code == 409

    reset = await _post(admin_cookie, f"/staff/{officer_id}/reset-password")
    assert reset.status_code == 200, reset.text
    temporary = reset.json()["temporary_password"]
    assert temporary not in caplog.text

    # Old session and old password stop working.
    assert (await _get(officer_cookie, "/auth/me")).status_code == 403
    old_login, _ = await _login_cookie(
        seed["slug"], seed["emails"][officer_id], PASSWORD, officer_secret
    )
    assert old_login.data.get("error") == "invalid_credentials"

    # Temporary password + existing MFA, then forced change blocks other endpoints.
    login, cookie = await _login_cookie(
        seed["slug"], seed["emails"][officer_id], temporary, officer_secret
    )
    assert cookie is not None, login.data
    assert login.data["must_change_password"] is True
    assert (await _get(cookie, "/members")).status_code == 403
    changed = await _post(
        cookie,
        "/me/password",
        {"current_password": temporary, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    assert (await _get(cookie, "/members")).status_code == 200

    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.cooperative_id',$1,true)", str(seed["cooperative_id"])
            )
            summary = await conn.fetchval(
                "SELECT summary::text FROM audit_logs WHERE cooperative_id=$1 "
                "AND action='staff_password_reset' ORDER BY created_at DESC LIMIT 1",
                seed["cooperative_id"],
            )
    finally:
        await conn.close()
    assert summary is not None
    assert temporary not in str(summary)
    assert str(officer_id) in str(summary)


async def test_cooperative_isolation(test_database: Any) -> None:
    seed_a = await _seed(test_database, ("admin", "admin", "officer"), "staff-iso-a")
    seed_b = await _seed(test_database, ("admin", "admin"), "staff-iso-b")
    admin_a, _admin2_a, officer_a = seed_a["user_ids"]
    admin_b = seed_b["user_ids"][0]
    cookie_a, _ = await _enrolled_cookie(seed_a["slug"], seed_a["emails"][admin_a])
    cookie_b, _ = await _enrolled_cookie(seed_b["slug"], seed_b["emails"][admin_b])
    # Admin of B cannot reset a user of A, and A's email may exist in B.
    assert (await _post(cookie_b, f"/staff/{officer_a}/reset-password")).status_code == 404
    created = await _post(
        cookie_b,
        "/staff",
        {
            "full_name": "Same Email",
            "email": seed_a["emails"][officer_a],
            "requested_role": "officer",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["role_proposal"] == "created"
    # The proposal exists only in B, never in A.
    assert len(await _pending_proposals(cookie_b)) == 1
    assert await _pending_proposals(cookie_a) == []
    assert admin_a != admin_b


async def _staff_roles(cookie: str, user_id: str) -> list[str]:
    staff = await _get(cookie, "/staff?page=1&page_size=100")
    assert staff.status_code == 200, staff.text
    for person in staff.json()["items"]:
        if person["user_id"] == user_id:
            return list(person["roles"])
    raise AssertionError("created staff account not listed")


async def _pending_proposals(cookie: str) -> list[dict[str, Any]]:
    proposals = await _get(cookie, "/role-change-proposals?status=pending&page=1&page_size=100")
    assert proposals.status_code == 200, proposals.text
    return list(proposals.json()["items"])


async def test_create_with_role_makes_pending_proposal_not_a_grant(
    test_database: Any, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(test_database, ("admin", "admin"), "staff-role-create")
    admin_id, admin2_id = seed["user_ids"]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    email = f"role-{uuid.uuid4().hex}@example.test"

    created = await _post(
        admin_cookie,
        "/staff",
        {"full_name": "Role Person", "email": email, "requested_role": "officer"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["role_proposal"] == "created"
    assert body["role_proposal_reason"] is None
    # The role is not granted by creation; one pending proposal exists.
    assert await _staff_roles(admin_cookie, body["user_id"]) == []
    pending = await _pending_proposals(admin_cookie)
    assert len(pending) == 1
    assert pending[0]["target_user_id"] == body["user_id"]
    assert pending[0]["role"] == "officer"
    assert pending[0]["action"] == "add"
    assert pending[0]["proposer_user_id"] == str(admin_id)

    # The creating admin cannot approve their own proposal.
    own = await _post(
        admin_cookie, f"/auth/role-change-proposals/{pending[0]['proposal_id']}/approve"
    )
    assert own.status_code == 403
    assert await _staff_roles(admin_cookie, body["user_id"]) == []

    # A different admin approves and only then does the role apply.
    admin2_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin2_id])
    approved = await _post(
        admin2_cookie, f"/auth/role-change-proposals/{pending[0]['proposal_id']}/approve"
    )
    assert approved.status_code == 200, approved.text
    assert await _staff_roles(admin_cookie, body["user_id"]) == ["officer"]

    # Audit names the requested role, never the temporary password.
    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.cooperative_id',$1,true)", str(seed["cooperative_id"])
            )
            summary = await conn.fetchval(
                "SELECT summary::text FROM audit_logs WHERE cooperative_id=$1 "
                "AND action='staff_created' ORDER BY created_at DESC LIMIT 1",
                seed["cooperative_id"],
            )
    finally:
        await conn.close()
    assert summary is not None
    assert "officer" in str(summary)
    assert body["temporary_password"] not in str(summary)
    assert body["temporary_password"] not in caplog.text


async def test_create_without_role_makes_no_proposal(test_database: Any) -> None:
    seed = await _seed(test_database, ("admin", "admin"), "staff-no-role")
    admin_id = seed["user_ids"][0]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    for requested in (None, ""):
        body_in: dict[str, Any] = {
            "full_name": "No Role",
            "email": f"norole-{uuid.uuid4().hex}@example.test",
        }
        if requested is not None:
            body_in["requested_role"] = requested
        created = await _post(admin_cookie, "/staff", body_in)
        assert created.status_code == 201, created.text
        assert created.json()["role_proposal"] == "not_requested"
        assert await _staff_roles(admin_cookie, created.json()["user_id"]) == []
    assert await _pending_proposals(admin_cookie) == []


async def test_create_with_role_single_admin_not_possible(test_database: Any) -> None:
    seed = await _seed(test_database, ("admin",), "staff-role-single")
    admin_id = seed["user_ids"][0]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    created = await _post(
        admin_cookie,
        "/staff",
        {
            "full_name": "Solo Role",
            "email": f"solo-{uuid.uuid4().hex}@example.test",
            "requested_role": "treasurer",
        },
    )
    # The account is still created, with no role and a plain reason.
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["role_proposal"] == "not_possible"
    assert "two active admins" in body["role_proposal_reason"]
    assert await _staff_roles(admin_cookie, body["user_id"]) == []
    assert await _pending_proposals(admin_cookie) == []


async def test_create_with_invalid_role_refused(test_database: Any) -> None:
    seed = await _seed(test_database, ("admin", "admin"), "staff-role-invalid")
    admin_id = seed["user_ids"][0]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    created = await _post(
        admin_cookie,
        "/staff",
        {
            "full_name": "Bad Role",
            "email": f"bad-{uuid.uuid4().hex}@example.test",
            "requested_role": "superuser",
        },
    )
    assert created.status_code == 422
    assert await _pending_proposals(admin_cookie) == []


async def _patch(cookie: str, path: str, body: dict[str, Any]) -> httpx.Response:
    async with _client(cookie) as client:
        csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]
        return await client.patch(f"/api/v1{path}", headers={"X-CSRF-Token": csrf}, json=body)


async def _staff_status(cookie: str, user_id: str) -> str:
    staff = await _get(cookie, "/staff?page=1&page_size=100")
    assert staff.status_code == 200, staff.text
    for person in staff.json()["items"]:
        if person["user_id"] == user_id:
            return str(person["status"])
    raise AssertionError("staff account not listed")


async def _audit_summary(test_database: Any, cooperative_id: Any, action: str) -> str:
    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT set_config('app.cooperative_id',$1,true)", str(cooperative_id)
            )
            summary = await conn.fetchval(
                "SELECT summary::text FROM audit_logs WHERE cooperative_id=$1 "
                "AND action=$2 ORDER BY created_at DESC LIMIT 1",
                cooperative_id,
                action,
            )
    finally:
        await conn.close()
    assert summary is not None
    return str(summary)


async def test_deactivate_blocks_login_revokes_sessions_reactivate_forces_change(
    test_database: Any,
) -> None:
    seed = await _seed(test_database, ("admin", "admin", "officer"), "staff-deactivate")
    admin_id, _admin2_id, officer_id = seed["user_ids"]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    officer_cookie, officer_secret = await _enrolled_cookie(
        seed["slug"], seed["emails"][officer_id]
    )
    assert (await _get(officer_cookie, "/auth/me")).status_code == 200

    # A staff Telegram link exists and must be deleted on deactivation.
    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        await conn.execute(
            "SELECT set_config('app.cooperative_id', $1, false)", str(seed["cooperative_id"])
        )
        await conn.execute(
            "INSERT INTO telegram_links (cooperative_id, user_id, chat_id) VALUES ($1, $2, $3)",
            seed["cooperative_id"],
            officer_id,
            f"chat-{seed['cooperative_id'].hex}",
        )
    finally:
        await conn.close()

    deactivated = await _post(admin_cookie, f"/staff/{officer_id}/deactivate")
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["status"] == "disabled"
    assert await _staff_status(admin_cookie, str(officer_id)) == "disabled"

    # Signed out everywhere and cannot log in again.
    assert (await _get(officer_cookie, "/auth/me")).status_code == 403
    login, cookie = await _login_cookie(
        seed["slug"], seed["emails"][officer_id], PASSWORD, officer_secret
    )
    assert cookie is None
    assert login.data.get("error") == "invalid_credentials"

    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        await conn.execute(
            "SELECT set_config('app.cooperative_id', $1, false)", str(seed["cooperative_id"])
        )
        links = await conn.fetchval(
            "SELECT count(*) FROM telegram_links WHERE cooperative_id=$1 AND user_id=$2",
            seed["cooperative_id"],
            officer_id,
        )
        live_sessions = await conn.fetchval(
            "SELECT count(*) FROM user_sessions WHERE cooperative_id=$1 AND user_id=$2 "
            "AND revoked_at IS NULL",
            seed["cooperative_id"],
            officer_id,
        )
    finally:
        await conn.close()
    assert links == 0
    assert live_sessions == 0

    summary = await _audit_summary(test_database, seed["cooperative_id"], "staff_deactivated")
    assert str(admin_id) in summary
    assert str(officer_id) in summary

    reactivated = await _post(admin_cookie, f"/staff/{officer_id}/reactivate")
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["status"] == "active"
    assert await _staff_status(admin_cookie, str(officer_id)) == "active"
    # Roles are unchanged by deactivation/reactivation.
    assert await _staff_roles(admin_cookie, str(officer_id)) == ["officer"]

    # Reactivation forces a password change before any other page.
    login, cookie = await _login_cookie(
        seed["slug"], seed["emails"][officer_id], PASSWORD, officer_secret
    )
    assert cookie is not None, login.data
    assert login.data["must_change_password"] is True
    assert (await _get(cookie, "/members")).status_code == 403
    changed = await _post(
        cookie,
        "/me/password",
        {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    assert (await _get(cookie, "/members")).status_code == 200

    summary = await _audit_summary(test_database, seed["cooperative_id"], "staff_reactivated")
    assert str(admin_id) in summary
    assert str(officer_id) in summary


async def test_deactivate_refusals(test_database: Any) -> None:
    seed = await _seed(
        test_database, ("admin", "admin", "officer", "treasurer"), "staff-deact-refuse"
    )
    admin_id, admin2_id, officer_id, treasurer_id = seed["user_ids"]
    admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
    officer_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][officer_id])

    # Yourself and a target who holds the admin role are refused.
    assert (await _post(admin_cookie, f"/staff/{admin_id}/deactivate")).status_code == 409
    admin_target = await _post(admin_cookie, f"/staff/{admin2_id}/deactivate")
    assert admin_target.status_code == 409
    assert "admin role" in admin_target.text
    # Non-admins cannot deactivate or reactivate anyone.
    assert (await _post(officer_cookie, f"/staff/{treasurer_id}/deactivate")).status_code == 403
    assert (await _post(officer_cookie, f"/staff/{treasurer_id}/reactivate")).status_code == 403

    # The disabled System account can be neither deactivated nor reactivated.
    system_id = uuid.uuid4()
    conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
    try:
        await conn.execute(
            "SELECT set_config('app.cooperative_id', $1, false)", str(seed["cooperative_id"])
        )
        await conn.execute(
            "INSERT INTO users (id, cooperative_id, email, password_hash, status, full_name) "
            "VALUES ($1, $2, 'system@ajo.invalid', 'unused', 'disabled', 'System')",
            system_id,
            seed["cooperative_id"],
        )
    finally:
        await conn.close()
    assert (await _post(admin_cookie, f"/staff/{system_id}/deactivate")).status_code == 409
    assert (await _post(admin_cookie, f"/staff/{system_id}/reactivate")).status_code == 409

    # Double deactivate / double reactivate are refused, not silent.
    assert (await _post(admin_cookie, f"/staff/{officer_id}/deactivate")).status_code == 200
    assert (await _post(admin_cookie, f"/staff/{officer_id}/deactivate")).status_code == 409
    assert (await _post(admin_cookie, f"/staff/{officer_id}/reactivate")).status_code == 200
    assert (await _post(admin_cookie, f"/staff/{officer_id}/reactivate")).status_code == 409
    # Unknown user is a plain 404.
    assert (await _post(admin_cookie, f"/staff/{uuid.uuid4()}/deactivate")).status_code == 404

    # The last active admin cannot be deactivated (here, themselves).
    solo = await _seed(test_database, ("admin", "officer"), "staff-deact-solo")
    solo_admin = solo["user_ids"][0]
    solo_cookie, _ = await _enrolled_cookie(solo["slug"], solo["emails"][solo_admin])
    assert (await _post(solo_cookie, f"/staff/{solo_admin}/deactivate")).status_code == 409


async def test_deactivated_officer_not_eligible_no_alert_no_badge(
    test_database: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example.test")
    get_settings.cache_clear()
    try:
        seed = await _seed(
            test_database,
            ("admin", "admin", "officer", "treasurer"),
            "staff-deact-eligible",
        )
        admin_id, _admin2_id, officer_id, treasurer_id = seed["user_ids"]
        admin_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][admin_id])
        officer_cookie, _ = await _enrolled_cookie(seed["slug"], seed["emails"][officer_id])
        treasurer_cookie, _ = await _enrolled_cookie(
            seed["slug"], seed["emails"][treasurer_id]
        )
        named = await _patch(admin_cookie, f"/staff/{officer_id}", {"full_name": "Officer Name"})
        assert named.status_code == 200, named.text

        member_id = uuid.uuid4()
        conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
        try:
            await conn.execute(
                "SELECT set_config('app.cooperative_id', $1, false)", str(seed["cooperative_id"])
            )
            await conn.execute(
                "INSERT INTO members (id, cooperative_id, member_no, full_name, phone_e164, "
                "status) VALUES ($1, $2, $3, 'Member One', '+2348000000000', 'active')",
                member_id,
                seed["cooperative_id"],
                f"M-{seed['cooperative_id'].hex[:8]}",
            )
        finally:
            await conn.close()

        async def record(reference: str) -> str:
            async with _client(officer_cookie) as client:
                csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]
                response = await client.post(
                    "/api/v1/payments",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": reference},
                    json={
                        "member_id": str(member_id),
                        "channel": "bank_transfer",
                        "purpose": "savings",
                        "amount_kobo": 100_000,
                        "provider_reference": reference,
                        "received_on": "2026-12-27",
                    },
                )
            assert response.status_code == 200, response.text
            return str(response.json()["id"])

        # While active, the treasurer is the eligible confirmer and is alerted.
        first_id = await record(f"DEACT-A-{seed['cooperative_id'].hex}")
        summary = await _get(treasurer_cookie, "/notifications/summary")
        assert summary.json()["payments"]["awaiting_confirmation"] == 1

        assert (await _post(admin_cookie, f"/staff/{treasurer_id}/deactivate")).status_code == 200
        # No badge for the deactivated treasurer: their session is gone.
        assert (await _get(treasurer_cookie, "/notifications/summary")).status_code == 403

        # A new pending payment now has nobody eligible: no alert, warning shown.
        second_id = await record(f"DEACT-B-{seed['cooperative_id'].hex}")
        listing = await _get(officer_cookie, "/payments?status=pending&page_size=100")
        assert listing.status_code == 200, listing.text
        item = next(i for i in listing.json()["items"] if i["id"] == second_id)
        assert item["no_eligible_confirmer"] is True
        officer_summary = await _get(officer_cookie, "/notifications/summary")
        assert officer_summary.json()["payments"]["awaiting_confirmation"] == 0

        conn = await asyncpg.connect(asyncpg_dsn(test_database.app_url))
        try:
            await conn.execute(
                "SELECT set_config('app.cooperative_id', $1, false)", str(seed["cooperative_id"])
            )
            rows = await conn.fetch(
                "SELECT recipient_user_id, entity_id FROM notifications "
                "WHERE cooperative_id=$1 AND kind='payment_confirmation'",
                seed["cooperative_id"],
            )
        finally:
            await conn.close()
        alerted = {(str(row["recipient_user_id"]), str(row["entity_id"])) for row in rows}
        assert (str(treasurer_id), first_id) in alerted
        assert (str(treasurer_id), second_id) not in alerted

        # Past payments and audit rows still show the recorder's name after
        # the recorder is deactivated; nothing is hard-deleted.
        assert (await _post(admin_cookie, f"/staff/{officer_id}/deactivate")).status_code == 200
        listing = await _get(admin_cookie, "/payments?status=pending&page_size=100")
        assert listing.status_code == 200, listing.text
        item = next(i for i in listing.json()["items"] if i["id"] == first_id)
        assert "Officer Name" in item["recorded_by_name"]
        audit = await _get(
            admin_cookie,
            f"/audit-events?action=payment_transfer_recorded&actor_id={officer_id}&page_size=100",
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["items"]
        assert "Officer Name" in audit.json()["items"][0]["actor_display_name"]
    finally:
        get_settings.cache_clear()


async def test_deactivate_cooperative_isolation(test_database: Any) -> None:
    seed_a = await _seed(test_database, ("admin", "admin", "officer"), "staff-deact-iso-a")
    seed_b = await _seed(test_database, ("admin", "admin"), "staff-deact-iso-b")
    admin_a, _admin2_a, officer_a = seed_a["user_ids"]
    admin_b = seed_b["user_ids"][0]
    cookie_a, _ = await _enrolled_cookie(seed_a["slug"], seed_a["emails"][admin_a])
    cookie_b, _ = await _enrolled_cookie(seed_b["slug"], seed_b["emails"][admin_b])
    # Admin of B cannot deactivate or reactivate a user of A.
    assert (await _post(cookie_b, f"/staff/{officer_a}/deactivate")).status_code == 404
    assert (await _post(cookie_b, f"/staff/{officer_a}/reactivate")).status_code == 404
    assert await _staff_status(cookie_a, str(officer_a)) == "active"
