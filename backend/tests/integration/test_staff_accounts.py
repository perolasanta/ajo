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
