"""Member-started payments from the Telegram bot (Paystack unit 3e-3).

Conversation state lives in ``member_telegram_pay_drafts`` (never only in
memory), one draft per member, expiring after 10 minutes. A replayed
Telegram ``update_id`` is a no-op. On confirmation the request is created
through the same collection service officers use, with no staff creator, so
every officer/treasurer stays an eligible confirmer. Replies name no other
member and show no balances; provider errors are shown as a short safe
message, never raw provider text.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.db import connection, transaction
from app.core.errors import AppError
from app.domains.payments import collections
from app.domains.payments.providers import CollectionProvider

MIN_AMOUNT_KOBO = 100_00  # 100 naira
# No cooperative policy setting caps a collection request, so the bot uses
# this constant maximum per request: 5,000,000 naira.
MAX_AMOUNT_KOBO = 5_000_000_00
MAX_OPEN_REQUESTS = 3
MAX_REQUESTS_PER_DAY = 10
_DRAFT_TTL = timedelta(minutes=10)
_WAT = ZoneInfo("Africa/Lagos")

_PURPOSES: tuple[tuple[str, str], ...] = (
    ("savings", "Savings"),
    ("shares", "Shares"),
    ("dues", "Dues"),
    ("loan_repayment", "Loan repayment"),
)
_PURPOSE_LABELS = dict(_PURPOSES)
_AMOUNT_RE = re.compile(r"\A(?:₦|NGN|N)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\Z", re.I)
_EMAIL_RE = re.compile(r"\A[^@\s]+@[^@\s]+\.[^@\s]+\Z")

_UNLINKED = "Please ask your cooperative officer to link your Telegram first."
_NO_EMAIL = "Your email is missing. Ask your officer to add it."
_SAFE_FAILURE = "We could not create your payment account. Please try again later."


def _naira(amount_kobo: int) -> str:
    return f"₦{amount_kobo // 100:,}.{amount_kobo % 100:02d}"


def parse_amount_kobo(text_value: str) -> int | None:
    """Parse a naira amount (max two decimals) to integer kobo, no floats."""
    match = _AMOUNT_RE.fullmatch(text_value.strip())
    if match is None:
        return None
    whole = int(match.group(1).replace(",", ""))
    fraction = (match.group(2) or "").ljust(2, "0")
    return whole * 100 + (int(fraction) if fraction else 0)


def _purpose_prompt() -> str:
    lines = ["What is this payment for? Reply with a number:"]
    lines += [f"{index}. {label}" for index, (_code, label) in enumerate(_PURPOSES, 1)]
    return "\n".join(lines)


def _parse_purpose(text_value: str) -> str | None:
    value = text_value.strip().lower().replace(" ", "_")
    if value.isdigit() and 1 <= int(value) <= len(_PURPOSES):
        return _PURPOSES[int(value) - 1][0]
    return value if value in _PURPOSE_LABELS else None


async def _active_cooperative_ids() -> list[uuid.UUID]:
    async with connection() as db_connection:
        result = await db_connection.execute(
            text(
                "SELECT cooperative_id FROM tenant_directory "
                "WHERE status='active' ORDER BY cooperative_id"
            )
        )
        return [uuid.UUID(str(value)) for value in result.scalars().all()]


async def _resolve_member(chat_id: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Chat -> (cooperative, member), checked inside each tenant transaction.

    ``member_telegram_links.chat_id`` is globally unique, so at most one
    cooperative can match; a chat can never act for another member.
    """
    for cooperative_id in await _active_cooperative_ids():
        async with transaction(cooperative_id) as session:
            member_id = await session.scalar(
                text(
                    "SELECT member_id FROM member_telegram_links "
                    "WHERE cooperative_id=:cid AND chat_id=:chat"
                ),
                {"cid": cooperative_id, "chat": chat_id},
            )
            if member_id is not None:
                return cooperative_id, uuid.UUID(str(member_id))
    return None


async def _limit_reply(session: Any, cid: uuid.UUID, member_id: uuid.UUID) -> str | None:
    open_count = await session.scalar(
        text(
            "SELECT count(*) FROM payment_collection_requests "
            "WHERE cooperative_id=:cid AND member_id=:member "
            "AND status='open' AND expires_at > now()"
        ),
        {"cid": cid, "member": member_id},
    )
    if int(open_count or 0) >= MAX_OPEN_REQUESTS:
        return (
            f"You already have {MAX_OPEN_REQUESTS} open payment requests. "
            "Please pay or wait for one to expire before starting another."
        )
    daily_count = await session.scalar(
        text(
            "SELECT count(*) FROM payment_collection_requests "
            "WHERE cooperative_id=:cid AND member_id=:member "
            "AND created_at > now() - interval '1 day'"
        ),
        {"cid": cid, "member": member_id},
    )
    if int(daily_count or 0) >= MAX_REQUESTS_PER_DAY:
        return (
            f"You have reached the limit of {MAX_REQUESTS_PER_DAY} payment "
            "requests today. Please try again tomorrow."
        )
    return None


async def _email_ok(session: Any, cid: uuid.UUID, member_id: uuid.UUID) -> bool:
    email = await session.scalar(
        text("SELECT email FROM members WHERE cooperative_id=:cid AND id=:member"),
        {"cid": cid, "member": member_id},
    )
    return bool(email and _EMAIL_RE.fullmatch(str(email).strip()))


async def handle_member_message(
    *,
    chat_id: str,
    text_value: str,
    update_id: int | None,
    provider: CollectionProvider | None,
) -> str | None:
    """One private-chat message -> reply text, or None for no reply."""
    command = text_value.strip().split()[0].lower().split("@")[0] if text_value.strip() else ""
    resolved = await _resolve_member(chat_id)
    if resolved is None:
        return _UNLINKED if command == "/pay" else None
    cid, member_id = resolved

    draft: dict[str, Any] | None = None
    async with transaction(cid) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33307))"),
            {"key": f"{cid}:member-pay:{member_id}"},
        )
        row = (
            (
                await session.execute(
                    text(
                        "SELECT step, purpose, loan_id, amount_kobo, last_update_id, "
                        "expires_at, created_at FROM member_telegram_pay_drafts "
                        "WHERE cooperative_id=:cid AND member_id=:member FOR UPDATE"
                    ),
                    {"cid": cid, "member": member_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        draft = dict(row) if row is not None else None

        if draft is not None and update_id is not None and draft["last_update_id"] == update_id:
            return None  # replayed Telegram update: creates nothing twice

        if command == "/cancel":
            await _delete_draft(session, cid, member_id)
            return "Payment cancelled. Send /pay to start again."

        if command == "/pay":
            if not await _email_ok(session, cid, member_id):
                return _NO_EMAIL
            limited = await _limit_reply(session, cid, member_id)
            if limited is not None:
                return limited
            await session.execute(
                text(
                    """INSERT INTO member_telegram_pay_drafts
                           (cooperative_id, member_id, chat_id, step, purpose,
                            loan_id, amount_kobo, last_update_id, expires_at)
                       VALUES (:cid, :member, :chat, 'purpose', NULL, NULL, NULL,
                               :update_id, now() + interval '10 minutes')
                       ON CONFLICT (cooperative_id, member_id) DO UPDATE
                         SET chat_id=EXCLUDED.chat_id, step='purpose',
                             purpose=NULL, loan_id=NULL, amount_kobo=NULL,
                             last_update_id=EXCLUDED.last_update_id,
                             expires_at=EXCLUDED.expires_at, created_at=now(),
                             updated_at=now()"""
                ),
                {
                    "cid": cid,
                    "member": member_id,
                    "chat": chat_id,
                    "update_id": update_id,
                },
            )
            return _purpose_prompt()

        if draft is None:
            return None
        if draft["expires_at"] <= datetime.now(UTC):
            await _delete_draft(session, cid, member_id)
            return "That payment draft has expired. Send /pay to start again."

        step = str(draft["step"])
        if step == "purpose":
            purpose = _parse_purpose(text_value)
            if purpose is None:
                await _touch(session, cid, member_id, update_id)
                return "Please reply with one of the numbers.\n" + _purpose_prompt()
            loan_id: uuid.UUID | None = None
            if purpose == "loan_repayment":
                loans = (
                    (
                        await session.execute(
                            text(
                                "SELECT id FROM loans WHERE cooperative_id=:cid "
                                "AND member_id=:member "
                                "AND status IN ('disbursed', 'repaying') "
                                "ORDER BY created_at, id"
                            ),
                            {"cid": cid, "member": member_id},
                        )
                    )
                    .scalars()
                    .all()
                )
                if not loans:
                    await _touch(session, cid, member_id, update_id)
                    return (
                        "You have no active loan to repay. "
                        "Please choose another purpose.\n" + _purpose_prompt()
                    )
                if len(loans) > 1:
                    await _touch(session, cid, member_id, update_id)
                    return (
                        "You have more than one active loan. Please ask your "
                        "officer to create this payment, or choose another "
                        "purpose.\n" + _purpose_prompt()
                    )
                loan_id = uuid.UUID(str(loans[0]))
            await session.execute(
                text(
                    "UPDATE member_telegram_pay_drafts SET step='amount', "
                    "purpose=:purpose, loan_id=:loan, last_update_id=:update_id, "
                    "expires_at=now() + interval '10 minutes', updated_at=now() "
                    "WHERE cooperative_id=:cid AND member_id=:member"
                ),
                {
                    "purpose": purpose,
                    "loan": loan_id,
                    "update_id": update_id,
                    "cid": cid,
                    "member": member_id,
                },
            )
            return f"How much do you want to pay for {_PURPOSE_LABELS[purpose]}? Reply with the amount in naira, for example 1000 or 1,000.50."

        if step == "amount":
            amount_kobo = parse_amount_kobo(text_value)
            if amount_kobo is None:
                await _touch(session, cid, member_id, update_id)
                return "Please reply with a valid amount in naira, for example 1000 or 1,000.50."
            if amount_kobo < MIN_AMOUNT_KOBO:
                await _touch(session, cid, member_id, update_id)
                return f"The minimum amount is {_naira(MIN_AMOUNT_KOBO)}. Please reply with a higher amount."
            if amount_kobo > MAX_AMOUNT_KOBO:
                await _touch(session, cid, member_id, update_id)
                return f"The maximum amount per request is {_naira(MAX_AMOUNT_KOBO)}. Please reply with a lower amount."
            await session.execute(
                text(
                    "UPDATE member_telegram_pay_drafts SET step='confirm', "
                    "amount_kobo=:amount, last_update_id=:update_id, "
                    "expires_at=now() + interval '10 minutes', updated_at=now() "
                    "WHERE cooperative_id=:cid AND member_id=:member"
                ),
                {
                    "amount": amount_kobo,
                    "update_id": update_id,
                    "cid": cid,
                    "member": member_id,
                },
            )
            purpose = str(draft["purpose"])
            return f"Pay {_naira(amount_kobo)} for {_PURPOSE_LABELS[purpose]}? Reply yes or no."

        # step == "confirm"
        answer = text_value.strip().lower()
        if answer in {"no", "n"}:
            await _delete_draft(session, cid, member_id)
            return "Payment cancelled. Send /pay to start again."
        if answer not in {"yes", "y"}:
            await _touch(session, cid, member_id, update_id)
            return "Please reply yes to continue or no to cancel."
        if not await _email_ok(session, cid, member_id):
            await _touch(session, cid, member_id, update_id)
            return _NO_EMAIL
        limited = await _limit_reply(session, cid, member_id)
        if limited is not None:
            await _touch(session, cid, member_id, update_id)
            return limited
        # Claim this update before calling the provider, so a replay of the
        # same update can never create a second request.
        await _touch(session, cid, member_id, update_id)
        purpose = str(draft["purpose"])
        amount_kobo = int(draft["amount_kobo"])
        loan_id = draft["loan_id"]
        draft_created = draft["created_at"]

    if provider is None:
        return _SAFE_FAILURE
    try:
        request = await collections.create_member_collection_request(
            cid,
            provider=provider,
            member_id=member_id,
            purpose=purpose,
            amount_kobo=amount_kobo,
            loan_id=uuid.UUID(str(loan_id)) if loan_id else None,
            idempotency_key=f"telegram-pay:{member_id}:{draft_created.isoformat()}",
        )
    except AppError:
        return _SAFE_FAILURE
    async with transaction(cid) as session:
        await _delete_draft(session, cid, member_id)
    expires = request.get("expires_at")
    expiry_text = ""
    if expires:
        expiry_text = (
            datetime.fromisoformat(str(expires)).astimezone(_WAT).strftime("%d %b %Y, %I:%M %p WAT")
        )
    return (
        f"Pay {_naira(amount_kobo)} for {_PURPOSE_LABELS[purpose]} by bank transfer:\n"
        f"Bank: {request.get('bank_name') or '-'}\n"
        f"Account number: {request.get('account_number') or '-'}\n"
        f"Account name: {request.get('account_name') or '-'}\n"
        f"Amount: {_naira(amount_kobo)}\n"
        f"Expires: {expiry_text}\n"
        "Your payment is credited after an officer or treasurer confirms it."
    )


async def _touch(session: Any, cid: uuid.UUID, member_id: uuid.UUID, update_id: int | None) -> None:
    await session.execute(
        text(
            "UPDATE member_telegram_pay_drafts SET last_update_id=:update_id, "
            "expires_at=now() + interval '10 minutes', updated_at=now() "
            "WHERE cooperative_id=:cid AND member_id=:member"
        ),
        {"update_id": update_id, "cid": cid, "member": member_id},
    )


async def _delete_draft(session: Any, cid: uuid.UUID, member_id: uuid.UUID) -> None:
    await session.execute(
        text(
            "DELETE FROM member_telegram_pay_drafts WHERE cooperative_id=:cid AND member_id=:member"
        ),
        {"cid": cid, "member": member_id},
    )
