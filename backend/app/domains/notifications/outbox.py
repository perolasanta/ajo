from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.domains.notifications import eligibility

logger = logging.getLogger(__name__)

_EMAIL_IN_MESSAGE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_UUID_IN_MESSAGE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
_PHONE_IN_MESSAGE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_CURRENCY_AMOUNT_IN_MESSAGE = re.compile(r"(?:[₦$€£]\s*\d[\d,]*(?:\.\d{1,2})?)")
_QUOTED_VALUE_IN_MESSAGE = re.compile(r"(['\"])(.*?)\1")
_SAFE_SQL_IDENTIFIERS = {
    "notifications",
    "notification_templates",
    "recipient_user_id",
    "entity_id",
    "cooperative_id",
    "member_id",
    "kind",
    "channel",
    "template_version",
    "status",
    "users",
    "user_roles",
}


def _safe_exception_message(exc: Exception) -> str:
    """Return a short driver-level diagnostic with likely business data redacted."""
    try:
        cause = getattr(exc, "orig", exc)
        lines = str(cause).splitlines()
        message = (lines[0] if lines else "")[:200]

        def redact_quoted_value(match: re.Match[str]) -> str:
            value = match.group(2)
            if value in _SAFE_SQL_IDENTIFIERS or value.startswith("notifications_"):
                return match.group(0)
            return "[redacted-value]"

        message = _QUOTED_VALUE_IN_MESSAGE.sub(redact_quoted_value, message)
        message = _EMAIL_IN_MESSAGE.sub("[redacted-address]", message)
        message = _UUID_IN_MESSAGE.sub("[redacted-id]", message)
        message = _PHONE_IN_MESSAGE.sub("[redacted-phone]", message)
        message = _CURRENCY_AMOUNT_IN_MESSAGE.sub("[redacted-amount]", message)
        return message[:200]
    except Exception:
        return "[unavailable]"


def encrypt_payload(payload: dict[str, Any]) -> str:
    key = get_settings().encryption_key
    if not key:
        raise RuntimeError("ENCRYPTION_KEY is required for notification outbox")
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return Fernet(key.encode()).encrypt(raw).decode("ascii")


def decrypt_payload(payload_encrypted: str) -> dict[str, Any]:
    key = get_settings().encryption_key
    if not key:
        raise RuntimeError("ENCRYPTION_KEY is required for notification outbox")
    try:
        decoded = json.loads(Fernet(key.encode()).decrypt(payload_encrypted.encode("ascii")))
    except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid encrypted notification payload") from exc
    if not isinstance(decoded, dict) or not all(isinstance(field, str) for field in decoded):
        raise ValueError("Invalid notification payload shape")
    return decoded


def build_action_payload(
    event_type: str,
    settings: Settings,
    *,
    entity_id: uuid.UUID | None = None,
    member_id: uuid.UUID | None = None,
) -> dict[str, str]:
    spec = eligibility.ACTION_SPECS[event_type]
    base = settings.public_base_url.rstrip("/")
    parsed = urlsplit(base)
    if (
        not parsed.netloc
        or parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("PUBLIC_BASE_URL must be an absolute public URL")
    if settings.app_env != "development" and parsed.scheme != "https":
        raise ValueError("PUBLIC_BASE_URL must use HTTPS outside development")
    if event_type == eligibility.WITHDRAWAL_APPROVAL and entity_id and member_id is None:
        raise ValueError("Withdrawal action links require a member ID")
    path = (
        spec.path.format(
            id=str(entity_id), member_id=str(member_id) if member_id is not None else ""
        )
        if entity_id
        else f"/{spec.section}"
    )
    return {
        "section": spec.section_label,
        "action_kind": spec.action_kind,
        "message": spec.sentence,
        "url": f"{base}{path}",
    }


async def enqueue_notification(
    session: AsyncSession,
    *,
    cooperative_id: uuid.UUID,
    member_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    channel: str = "sms",
    template_version: str = "v1",
) -> uuid.UUID:
    notification_id = uuid.uuid4()
    await session.execute(
        text("""INSERT INTO notifications
      (id,cooperative_id,member_id,kind,channel,template_version,payload_encrypted)
      VALUES(:id,:cid,:member,:kind,:channel,:template_version,:payload)"""),
        {
            "id": notification_id,
            "cid": cooperative_id,
            "member": member_id,
            "kind": kind,
            "channel": channel,
            "template_version": template_version,
            "payload": encrypt_payload(payload),
        },
    )
    return notification_id


COLLECTION_PAY_DETAILS = "collection_pay_details"
_COLLECTION_PAY_DETAILS_NAMESPACE = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")


async def enqueue_collection_pay_details(
    session: AsyncSession,
    *,
    cooperative_id: uuid.UUID,
    member_id: uuid.UUID,
    request_id: uuid.UUID,
    payload: dict[str, Any],
) -> bool:
    """Queue pay details to the member's linked Telegram chat, once.

    Member-facing kind (not a staff ACTION_SPECS kind): the row carries
    member_id with no recipient_user_id, so staff alerts never contain
    these details. The notification id is derived from the collection
    request id, so a duplicate creation attempt cannot queue a second
    message. Returns False when the member has no linked chat.
    """
    linked = await session.scalar(
        text("SELECT 1 FROM member_telegram_links WHERE cooperative_id=:cid AND member_id=:member"),
        {"cid": cooperative_id, "member": member_id},
    )
    if linked is None:
        return False
    await session.execute(
        text(
            """INSERT INTO notifications
              (id,cooperative_id,member_id,kind,channel,template_version,payload_encrypted)
              VALUES(:id,:cid,:member,:kind,'telegram','v1',:payload)
              ON CONFLICT (id) DO NOTHING"""
        ),
        {
            "id": uuid.uuid5(_COLLECTION_PAY_DETAILS_NAMESPACE, str(request_id)),
            "cid": cooperative_id,
            "member": member_id,
            "kind": COLLECTION_PAY_DETAILS,
            "payload": encrypt_payload(payload),
        },
    )
    return True


async def get_eligible_action_recipients(
    session: AsyncSession,
    cooperative_id: uuid.UUID,
    event_type: str,
    entity_id: uuid.UUID,
    *,
    as_of_date: date | None = None,
) -> tuple[eligibility.ActionRecipient, ...]:
    if as_of_date is None:
        return await eligibility.get_action_recipients(
            session, cooperative_id, event_type, entity_id
        )
    return await eligibility.get_action_recipients(
        session, cooperative_id, event_type, entity_id, as_of_date=as_of_date
    )


async def enqueue_action_notifications(
    session: AsyncSession,
    cooperative_id: uuid.UUID,
    event_type: str,
    entity_id: uuid.UUID,
    *,
    as_of_date: date | None = None,
) -> None:
    if as_of_date is None:
        recipients = await get_eligible_action_recipients(
            session, cooperative_id, event_type, entity_id
        )
    else:
        recipients = await get_eligible_action_recipients(
            session, cooperative_id, event_type, entity_id, as_of_date=as_of_date
        )
    if not recipients:
        return
    settings = get_settings()
    if not settings.email_enabled and not settings.telegram_enabled:
        return
    member_id: uuid.UUID | None = None
    if event_type == eligibility.WITHDRAWAL_APPROVAL:
        member_id = await session.scalar(
            text(
                "SELECT member_id FROM withdrawal_requests "
                "WHERE cooperative_id=:cid AND id=:id AND status='pending'"
            ),
            {"cid": cooperative_id, "id": entity_id},
        )
        if member_id is None:
            return
    payload = encrypt_payload(
        build_action_payload(event_type, settings, entity_id=entity_id, member_id=member_id)
    )
    for recipient in recipients:
        channels: list[str] = []
        if settings.email_enabled:
            channels.append("email")
        if settings.telegram_enabled:
            linked = await session.execute(
                text("SELECT 1 FROM telegram_links WHERE cooperative_id=:cid AND user_id=:user_id"),
                {"cid": cooperative_id, "user_id": recipient.user_id},
            )
            if linked.scalar_one_or_none() is not None:
                channels.append("telegram")
        for channel in channels:
            await session.execute(
                text("""INSERT INTO notifications
              (id,cooperative_id,member_id,recipient_user_id,kind,entity_id,channel,template_version,payload_encrypted)
              VALUES(:id,:cid,:member_id,:recipient_user_id,:kind,:entity_id,:channel,:template_version,:payload)
              ON CONFLICT (cooperative_id,recipient_user_id,channel,kind,entity_id)
                WHERE recipient_user_id IS NOT NULL DO NOTHING"""),
                {
                    "id": uuid.uuid4(),
                    "cid": cooperative_id,
                    "member_id": None,
                    "recipient_user_id": recipient.user_id,
                    "kind": event_type,
                    "entity_id": entity_id,
                    "channel": channel,
                    "template_version": "v1",
                    "payload": payload,
                },
            )


async def enqueue_action_notifications_safely(
    session: AsyncSession,
    cooperative_id: uuid.UUID,
    event_type: str,
    entity_id: uuid.UUID,
    *,
    as_of_date: date | None = None,
) -> None:
    """Attempt enqueue in a savepoint so notification errors cannot abort the action."""
    try:
        async with session.begin_nested():
            if as_of_date is None:
                await enqueue_action_notifications(session, cooperative_id, event_type, entity_id)
            else:
                await enqueue_action_notifications(
                    session, cooperative_id, event_type, entity_id, as_of_date=as_of_date
                )
    except Exception as exc:
        exception_class = type(exc).__name__
        exception_message = _safe_exception_message(exc)
        logger.error(
            "action_notification_enqueue_failed event_type=%s entity_id=%s exception_class=%s exception_message=%s",
            event_type,
            entity_id,
            exception_class,
            exception_message,
            extra={
                "event_type": event_type,
                "entity_id": str(entity_id),
                "exception_class": exception_class,
                "exception_message": exception_message,
            },
        )
