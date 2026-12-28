from __future__ import annotations

import hmac
import re
import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import current_session, require_csrf
from app.core.config import get_settings
from app.core.db import transaction
from app.core.errors import Conflict, Forbidden, NotFound
from app.domains.audit.service import append_audit
from app.domains.auth.service import CurrentSession
from app.domains.channels.telegram import decode_token_tenant, make_link_token, token_hash
from app.domains.payments.member_bot import handle_member_message

router = APIRouter(tags=["telegram"])
webhook_router = APIRouter(tags=["telegram-webhook"])


def get_bot_collection_provider() -> Any:
    """Collection provider for member-started bot payments, or None.

    Lazy so /start linking keeps working when Paystack is not configured.
    """
    from app.api.payments import get_collection_provider
    from app.domains.payments.collections import ProviderUnavailable

    try:
        return get_collection_provider()
    except ProviderUnavailable:
        return None


_TOKEN_RE = re.compile(r"\A[A-Za-z0-9_-]{23,64}\Z")


@router.get("/me/telegram")
async def get_telegram_link(
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, bool]:
    async with transaction(current.cooperative_id) as session:
        row = await session.execute(
            text("SELECT 1 FROM telegram_links WHERE cooperative_id=:c AND user_id=:u"),
            {"c": current.cooperative_id, "u": current.user_id},
        )
        return {"linked": row.scalar_one_or_none() is not None}


@router.post("/me/telegram/link-token", dependencies=[Depends(require_csrf)])
async def create_link_token(
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, str | int]:
    settings = get_settings()
    if not settings.telegram_enabled:
        raise HTTPException(status_code=404, detail="Not found")
    if not settings.telegram_bot_username:
        raise Conflict("Telegram linking is not configured")
    token = make_link_token(current.cooperative_id)
    async with transaction(current.cooperative_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"telegram-link:{current.cooperative_id}:{current.user_id}"},
        )
        counts = await session.execute(
            text(
                "SELECT count(*) FILTER (WHERE used_at IS NULL AND expires_at > now()), count(*) FILTER (WHERE created_at > now()-interval '1 hour') FROM telegram_link_tokens WHERE cooperative_id=:c AND user_id=:u"
            ),
            {"c": current.cooperative_id, "u": current.user_id},
        )
        live, recent = counts.one()
        if live >= 3 or recent >= 10:
            raise Forbidden("Telegram linking rate limit reached")
        await session.execute(
            text(
                "INSERT INTO telegram_link_tokens (cooperative_id,user_id,token_hash,expires_at) VALUES (:c,:u,:h,now()+interval '10 minutes')"
            ),
            {"c": current.cooperative_id, "u": current.user_id, "h": token_hash(token)},
        )
        await append_audit(
            session,
            cooperative_id=current.cooperative_id,
            actor_user_id=current.user_id,
            role=current.roles[0] if current.roles else None,
            action="telegram_link_created",
            entity_type="telegram_link",
            entity_id=None,
            summary={},
            channel="web",
            ip=None,
        )
    username = settings.telegram_bot_username.lstrip("@")
    return {"deep_link": f"https://t.me/{quote(username)}?start={token}", "expires_in_seconds": 600}


@router.delete("/me/telegram", dependencies=[Depends(require_csrf)])
async def unlink_telegram(
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, bool]:
    async with transaction(current.cooperative_id) as session:
        await session.execute(
            text("DELETE FROM telegram_links WHERE cooperative_id=:c AND user_id=:u"),
            {"c": current.cooperative_id, "u": current.user_id},
        )
        await append_audit(
            session,
            cooperative_id=current.cooperative_id,
            actor_user_id=current.user_id,
            role=current.roles[0] if current.roles else None,
            action="telegram_unlinked",
            entity_type="telegram_link",
            entity_id=None,
            summary={},
            channel="web",
            ip=None,
        )
    return {"linked": False}


def _require_member_link_role(current: CurrentSession) -> None:
    if not set(current.roles).intersection({"officer", "treasurer"}):
        raise Forbidden("Only an officer or treasurer can manage member Telegram linking")


async def _require_member(
    session: AsyncSession, cooperative_id: uuid.UUID, member_id: uuid.UUID
) -> None:
    row = await session.execute(
        text("SELECT 1 FROM members WHERE cooperative_id=:c AND id=:m"),
        {"c": cooperative_id, "m": member_id},
    )
    if row.scalar_one_or_none() is None:
        raise NotFound("Member not found")


@router.get("/members/{member_id}/telegram")
async def get_member_telegram_link(
    member_id: uuid.UUID,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, bool]:
    _require_member_link_role(current)
    async with transaction(current.cooperative_id) as session:
        await _require_member(session, current.cooperative_id, member_id)
        row = await session.execute(
            text("SELECT 1 FROM member_telegram_links WHERE cooperative_id=:c AND member_id=:m"),
            {"c": current.cooperative_id, "m": member_id},
        )
        return {"linked": row.scalar_one_or_none() is not None}


@router.post("/members/{member_id}/telegram/link-token", dependencies=[Depends(require_csrf)])
async def create_member_link_token(
    member_id: uuid.UUID,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, str | int]:
    _require_member_link_role(current)
    settings = get_settings()
    if not settings.telegram_enabled:
        raise HTTPException(status_code=404, detail="Not found")
    token = make_link_token(current.cooperative_id)
    async with transaction(current.cooperative_id) as session:
        await _require_member(session, current.cooperative_id, member_id)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"member-telegram-link:{current.cooperative_id}:{member_id}"},
        )
        linked = await session.execute(
            text("SELECT 1 FROM member_telegram_links WHERE cooperative_id=:c AND member_id=:m"),
            {"c": current.cooperative_id, "m": member_id},
        )
        if linked.scalar_one_or_none() is not None:
            raise Conflict("Member is already linked to Telegram; unlink first")
        counts = await session.execute(
            text(
                "SELECT count(*) FILTER (WHERE used_at IS NULL AND expires_at > now()), "
                "count(*) FILTER (WHERE created_at > now()-interval '1 hour') "
                "FROM member_telegram_link_tokens WHERE cooperative_id=:c AND member_id=:m"
            ),
            {"c": current.cooperative_id, "m": member_id},
        )
        live, recent = counts.one()
        if live >= 3 or recent >= 10:
            raise Forbidden("Telegram linking rate limit reached")
        await session.execute(
            text(
                "INSERT INTO member_telegram_link_tokens "
                "(cooperative_id,member_id,token_hash,expires_at,created_by) "
                "VALUES (:c,:m,:h,now()+interval '24 hours',:u)"
            ),
            {
                "c": current.cooperative_id,
                "m": member_id,
                "h": token_hash(token),
                "u": current.user_id,
            },
        )
        await append_audit(
            session,
            cooperative_id=current.cooperative_id,
            actor_user_id=current.user_id,
            role=current.roles[0] if current.roles else None,
            action="member_telegram_link_created",
            entity_type="member_telegram_link",
            entity_id=str(member_id),
            summary={},
            channel="web",
            ip=None,
        )
    result: dict[str, str | int] = {"code": token, "expires_in_seconds": 24 * 60 * 60}
    username = settings.telegram_bot_username.lstrip("@")
    if username:
        # The plain code is returned once here and never logged or persisted;
        # only its hash is stored above.
        result["deep_link"] = f"https://t.me/{quote(username)}?start={token}"
    return result


@router.delete("/members/{member_id}/telegram", dependencies=[Depends(require_csrf)])
async def unlink_member_telegram(
    member_id: uuid.UUID,
    current: Annotated[CurrentSession, Depends(current_session)],
) -> dict[str, bool]:
    _require_member_link_role(current)
    async with transaction(current.cooperative_id) as session:
        await _require_member(session, current.cooperative_id, member_id)
        await session.execute(
            text("DELETE FROM member_telegram_links WHERE cooperative_id=:c AND member_id=:m"),
            {"c": current.cooperative_id, "m": member_id},
        )
        await append_audit(
            session,
            cooperative_id=current.cooperative_id,
            actor_user_id=current.user_id,
            role=current.roles[0] if current.roles else None,
            action="member_telegram_unlinked",
            entity_type="member_telegram_link",
            entity_id=str(member_id),
            summary={},
            channel="web",
            ip=None,
        )
    return {"linked": False}


@webhook_router.post("/webhooks/telegram")
async def telegram_webhook(
    request: Request,
    provider: Annotated[Any, Depends(get_bot_collection_provider)],
) -> JSONResponse:
    settings = get_settings()
    if not settings.telegram_enabled:
        return JSONResponse({"ok": True})
    secret = settings.telegram_webhook_secret
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(supplied, secret):
        return JSONResponse({"ok": True}, status_code=200)
    try:
        update: dict[str, Any] = await request.json()
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        text_value = message.get("text")
        chat_id = chat.get("id")
        if (
            chat.get("type") != "private"
            or not isinstance(text_value, str)
            or not isinstance(chat_id, (str, int))
        ):
            return JSONResponse({"ok": True})
        pieces = text_value.split()
        if not pieces or pieces[0].lower().split("@")[0] != "/start":
            update_id = update.get("update_id")
            reply = await handle_member_message(
                chat_id=str(chat_id),
                text_value=text_value,
                update_id=update_id if isinstance(update_id, int) else None,
                provider=provider,
            )
            if reply is not None:
                await _reply(settings.telegram_bot_token, chat_id, reply)
            return JSONResponse({"ok": True})
        token = pieces[1] if len(pieces) == 2 and pieces[0] == "/start" else ""
        cooperative_id = decode_token_tenant(token) if _TOKEN_RE.fullmatch(token) else None
        linked = False
        member_linked = False
        if cooperative_id is not None:
            async with transaction(cooperative_id) as session:
                result = await session.execute(
                    text(
                        "SELECT user_id FROM telegram_link_tokens WHERE cooperative_id=:c AND token_hash=:h AND used_at IS NULL AND expires_at>now() FOR UPDATE"
                    ),
                    {"c": cooperative_id, "h": token_hash(token)},
                )
                row = result.first()
                if row:
                    user_id = row[0]
                    inserted = await session.execute(
                        text(
                            "INSERT INTO telegram_links (cooperative_id,user_id,chat_id) "
                            "VALUES (:c,:u,:chat) ON CONFLICT DO NOTHING RETURNING user_id"
                        ),
                        {"c": cooperative_id, "u": user_id, "chat": str(chat_id)},
                    )
                    if inserted.scalar_one_or_none() is not None:
                        await session.execute(
                            text(
                                "UPDATE telegram_link_tokens SET used_at=now() "
                                "WHERE cooperative_id=:c AND token_hash=:h"
                            ),
                            {"c": cooperative_id, "h": token_hash(token)},
                        )
                        await append_audit(
                            session,
                            cooperative_id=cooperative_id,
                            actor_user_id=user_id,
                            role=None,
                            action="telegram_linked",
                            entity_type="telegram_link",
                            entity_id=None,
                            summary={},
                            channel="telegram",
                            ip=None,
                        )
                        linked = True
                else:
                    member_result = await session.execute(
                        text(
                            "SELECT member_id FROM member_telegram_link_tokens "
                            "WHERE cooperative_id=:c AND token_hash=:h "
                            "AND used_at IS NULL AND expires_at>now() FOR UPDATE"
                        ),
                        {"c": cooperative_id, "h": token_hash(token)},
                    )
                    member_row = member_result.first()
                    if member_row:
                        member_id = member_row[0]
                        inserted = await session.execute(
                            text(
                                "INSERT INTO member_telegram_links "
                                "(cooperative_id,member_id,chat_id) "
                                "VALUES (:c,:m,:chat) ON CONFLICT DO NOTHING "
                                "RETURNING member_id"
                            ),
                            {"c": cooperative_id, "m": member_id, "chat": str(chat_id)},
                        )
                        if inserted.scalar_one_or_none() is not None:
                            await session.execute(
                                text(
                                    "UPDATE member_telegram_link_tokens SET used_at=now() "
                                    "WHERE cooperative_id=:c AND token_hash=:h"
                                ),
                                {"c": cooperative_id, "h": token_hash(token)},
                            )
                            await append_audit(
                                session,
                                cooperative_id=cooperative_id,
                                actor_user_id=None,
                                role=None,
                                action="member_telegram_linked",
                                entity_type="member_telegram_link",
                                entity_id=str(member_id),
                                summary={},
                                channel="telegram",
                                ip=None,
                            )
                            member_linked = True
        await _reply(
            settings.telegram_bot_token,
            chat_id,
            "Connected. You will get action alerts here."
            if linked
            else "Connected. You will receive messages from your cooperative here."
            if member_linked
            else "Unable to connect this account.",
        )
    except Exception:
        return JSONResponse({"ok": True})
    return JSONResponse({"ok": True})


async def _reply(bot_token: str, chat_id: str | int, message: str) -> None:
    if not bot_token:
        return
    import httpx

    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": message},
            )
    except httpx.HTTPError:
        return
