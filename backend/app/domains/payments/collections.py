"""Collection requests: officer-created Paystack pay-with-transfer intents.

The request row is written first (status ``failed`` until the provider
confirms, so a crash never leaves an apparently active request without pay
details), the provider is called outside the database transaction, then the
pay details are stored and the request opens. The Paystack reference is
derived from the collection request id, so a retry with the same
idempotency key reuses the same reference and cannot double-create.
Nothing here posts to the ledger or confirms a payment; the webhook creates
the pending payment and a different officer/treasurer confirms it.
"""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import transaction
from app.core.errors import AppError, Conflict, Forbidden, NotFound, UnprocessableEntity
from app.domains.audit.service import append_audit
from app.domains.auth.service import CurrentSession
from app.domains.notifications.outbox import enqueue_collection_pay_details
from app.domains.payments.providers import (
    CollectionProvider,
    CollectionProviderError,
    ProviderDownError,
    ProviderRejectedError,
)

_WRITE_ROLES = {"officer", "treasurer"}
_READ_ROLES = {"officer", "treasurer", "admin", "auditor"}
_PURPOSES = {"savings", "shares", "dues", "loan_repayment"}
_EXPIRY = timedelta(hours=24)


class ProviderUnavailable(AppError):
    status_code = 503
    code = "provider_unavailable"


class ProviderFailed(AppError):
    status_code = 502
    code = "provider_failed"


def _role(current: CurrentSession, allowed: set[str]) -> str:
    role = next((item for item in current.roles if item in allowed), None)
    if role is None:
        raise Forbidden("This role cannot perform the collection action")
    return role


_SELECT = """
    SELECT r.id, r.member_id, m.full_name AS member_name, m.member_no,
           r.purpose, r.loan_id, r.expected_amount_kobo, r.provider,
           r.reference, r.channel, r.expires_at, r.status, r.payment_id,
           r.account_number, r.account_name, r.bank_name, r.checkout_url,
           r.provider_account_expires_at, r.paid_amount_kobo,
           r.failure_reason, r.created_by, r.created_at,
           creator.full_name AS creator_full_name,
           (creator.id IS NOT NULL) AS creator_exists,
           EXISTS (SELECT 1 FROM member_telegram_links link
                    WHERE link.cooperative_id = r.cooperative_id
                      AND link.member_id = r.member_id) AS member_on_telegram
      FROM payment_collection_requests r
      JOIN members m ON m.cooperative_id = r.cooperative_id AND m.id = r.member_id
      LEFT JOIN users creator
        ON creator.cooperative_id = r.cooperative_id AND creator.id = r.created_by
     WHERE r.cooperative_id = :cid
"""


def _request_dict(row: Any) -> dict[str, Any]:
    status = str(row["status"])
    # One expiry only: the earlier of the request expiry and the
    # provider's transfer-account expiry (Paystack caps at 8 hours).
    expires_at = row["expires_at"]
    provider_expires_at = row["provider_account_expires_at"]
    if provider_expires_at is not None and (expires_at is None or provider_expires_at < expires_at):
        expires_at = provider_expires_at
    if status == "open" and expires_at is not None and expires_at <= datetime.now(UTC):
        status = "expired"
    if row["created_by"] is None or not row["creator_exists"]:
        created_by_name = "Unknown user"
    else:
        created_by_name = row["creator_full_name"] or "Unnamed user"
    return {
        "id": str(row["id"]),
        "member_id": str(row["member_id"]),
        "member_name": row["member_name"],
        "member_no": row["member_no"],
        "purpose": row["purpose"],
        "loan_id": str(row["loan_id"]) if row["loan_id"] else None,
        "expected_amount_kobo": int(row["expected_amount_kobo"]),
        "provider": row["provider"],
        "reference": row["reference"],
        "channel": row["channel"],
        "status": status,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "account_number": row["account_number"],
        "account_name": row["account_name"],
        "bank_name": row["bank_name"],
        "checkout_url": row["checkout_url"],
        "member_on_telegram": bool(row["member_on_telegram"]),
        "payment_id": str(row["payment_id"]) if row["payment_id"] else None,
        "paid_amount_kobo": row["paid_amount_kobo"],
        "failure_reason": row["failure_reason"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "created_by_name": created_by_name,
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


async def _fetch(session: AsyncSession, cid: uuid.UUID, request_id: uuid.UUID) -> Any:
    return (
        (await session.execute(text(_SELECT + " AND r.id = :id"), {"cid": cid, "id": request_id}))
        .mappings()
        .one_or_none()
    )


async def _request_hash(session: AsyncSession, payload: dict[str, Any]) -> bytes:
    result = await session.scalar(
        text("SELECT canonical_request_hash(CAST(:payload AS jsonb))"),
        {"payload": json.dumps(payload, separators=(",", ":"))},
    )
    if result is None:
        raise RuntimeError("Could not calculate collection request hash")
    return bytes(result)


async def set_paystack_subaccount(
    current: CurrentSession, *, subaccount_code: str, ip: str | None = None
) -> dict[str, Any]:
    """Record the cooperative's Paystack sub-account code (admin only)."""
    role = _role(current, {"admin"})
    code = subaccount_code.strip()
    if not code or len(code) > 160:
        raise UnprocessableEntity("Sub-account code is invalid")
    cid = current.cooperative_id
    async with transaction(cid) as session:
        account_id = await session.scalar(
            text(
                """INSERT INTO payment_provider_accounts
                       (cooperative_id, provider, subaccount_code, status, created_by)
                   VALUES (:cid, 'paystack', :code, 'active', :actor)
                   ON CONFLICT (cooperative_id, provider) DO UPDATE
                     SET subaccount_code = EXCLUDED.subaccount_code,
                         status = 'active', updated_at = now()
                   RETURNING id"""
            ),
            {"cid": cid, "code": code, "actor": current.user_id},
        )
        await append_audit(
            session,
            cooperative_id=cid,
            actor_user_id=current.user_id,
            role=role,
            action="payment_provider_account_updated",
            entity_type="payment_provider_account",
            entity_id=str(account_id),
            summary={"provider": "paystack", "status": "active"},
            channel="api",
            ip=ip,
        )
    return {"provider": "paystack", "subaccount_code": code, "status": "active"}


async def create_collection_request(
    current: CurrentSession,
    *,
    provider: CollectionProvider,
    member_id: uuid.UUID,
    purpose: str,
    amount_kobo: int,
    loan_id: uuid.UUID | None = None,
    idempotency_key: str,
    ip: str | None = None,
) -> dict[str, Any]:
    role = _role(current, _WRITE_ROLES)
    return await _create_collection_request(
        current.cooperative_id,
        actor_user_id=current.user_id,
        role=role,
        audit_channel="api",
        notify_member=True,
        provider=provider,
        member_id=member_id,
        purpose=purpose,
        amount_kobo=amount_kobo,
        loan_id=loan_id,
        idempotency_key=idempotency_key,
        ip=ip,
    )


async def create_member_collection_request(
    cooperative_id: uuid.UUID,
    *,
    provider: CollectionProvider,
    member_id: uuid.UUID,
    purpose: str,
    amount_kobo: int,
    loan_id: uuid.UUID | None = None,
    idempotency_key: str,
) -> dict[str, Any]:
    """Member-started request (unit 3e-3): no staff creator.

    ``created_by`` stays NULL, so the shared eligibility function excludes
    nobody and every officer/treasurer can confirm. The bot replies with the
    pay details itself, so no outbox pay-details message is queued.
    """
    return await _create_collection_request(
        cooperative_id,
        actor_user_id=None,
        role=None,
        audit_channel="telegram",
        notify_member=False,
        provider=provider,
        member_id=member_id,
        purpose=purpose,
        amount_kobo=amount_kobo,
        loan_id=loan_id,
        idempotency_key=idempotency_key,
        ip=None,
    )


async def _create_collection_request(
    cid: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None,
    role: str | None,
    audit_channel: str,
    notify_member: bool,
    provider: CollectionProvider,
    member_id: uuid.UUID,
    purpose: str,
    amount_kobo: int,
    loan_id: uuid.UUID | None = None,
    idempotency_key: str,
    ip: str | None = None,
) -> dict[str, Any]:
    if purpose not in _PURPOSES:
        raise UnprocessableEntity("Payment purpose is invalid")
    if amount_kobo <= 0:
        raise UnprocessableEntity("Collection amount must be positive kobo")
    if (purpose == "loan_repayment") != (loan_id is not None):
        raise UnprocessableEntity(
            "Loan repayments require a loan; other purposes must not include one"
        )
    if not idempotency_key.strip():
        raise UnprocessableEntity("Idempotency key is required")
    payload = {
        "operation": "collection_request_create",
        "member_id": str(member_id),
        "purpose": purpose,
        "loan_id": str(loan_id) if loan_id else None,
        "amount_kobo": amount_kobo,
    }
    async with transaction(cid) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33305))"),
            {"key": f"{cid}:collection-create:{idempotency_key}"},
        )
        request_hash = await _request_hash(session, payload)
        existing = (
            (
                await session.execute(
                    text(
                        "SELECT id, request_hash, status FROM payment_collection_requests "
                        "WHERE cooperative_id = :cid AND idempotency_key = :key"
                    ),
                    {"cid": cid, "key": idempotency_key},
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["request_hash"] is None or not hmac.compare_digest(
                bytes(existing["request_hash"]), request_hash
            ):
                raise Conflict("Idempotency key was reused with a different payload")
            if existing["status"] != "failed":
                row = await _fetch(session, cid, existing["id"])
                return _request_dict(row)
            request_id = existing["id"]
        else:
            request_id = uuid.uuid4()

        member = (
            (
                await session.execute(
                    text("SELECT email FROM members WHERE cooperative_id = :cid AND id = :mid"),
                    {"cid": cid, "mid": member_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if member is None:
            raise NotFound("Member not found")
        email = (member["email"] or "").strip()
        if not email:
            raise UnprocessableEntity("Member has no email address; add one first")
        if purpose == "loan_repayment":
            loan_member = await session.scalar(
                text("SELECT member_id FROM loans WHERE cooperative_id = :cid AND id = :loan"),
                {"cid": cid, "loan": loan_id},
            )
            if loan_member != member_id:
                raise NotFound("Loan for member not found")
        subaccount_code = await session.scalar(
            text(
                "SELECT subaccount_code FROM payment_provider_accounts "
                "WHERE cooperative_id = :cid AND provider = 'paystack' "
                "AND status = 'active'"
            ),
            {"cid": cid},
        )
        if not subaccount_code:
            raise Conflict("Paystack sub-account is not configured for this cooperative")
        reference = f"ajo-{request_id.hex}"
        expires_at = datetime.now(UTC) + _EXPIRY
        if existing is None:
            await session.execute(
                text(
                    """INSERT INTO payment_collection_requests
                           (id, cooperative_id, member_id, purpose, loan_id,
                            expected_amount_kobo, provider, reference, channel,
                            expires_at, status, created_by, idempotency_key,
                            request_hash)
                       VALUES (:id, :cid, :member, :purpose, :loan, :amount,
                               'paystack', :reference, 'bank_transfer', :expires,
                               'failed', :actor, :key, :hash)"""
                ),
                {
                    "id": request_id,
                    "cid": cid,
                    "member": member_id,
                    "purpose": purpose,
                    "loan": loan_id,
                    "amount": amount_kobo,
                    "reference": reference,
                    "expires": expires_at,
                    "actor": actor_user_id,
                    "key": idempotency_key,
                    "hash": request_hash,
                },
            )
        else:
            await session.execute(
                text(
                    "UPDATE payment_collection_requests SET expires_at = :expires, "
                    "failure_reason = NULL, updated_at = now() "
                    "WHERE cooperative_id = :cid AND id = :id"
                ),
                {"expires": expires_at, "cid": cid, "id": request_id},
            )

    try:
        channel = await provider.create_collection_channel(
            cooperative_id=cid,
            member_id=member_id,
            purpose=purpose,
            amount_kobo=amount_kobo,
            reference=reference,
            channel="bank_transfer",
            email=email,
            subaccount_code=str(subaccount_code),
            expires_at=expires_at,
        )
    except CollectionProviderError as exc:
        async with transaction(cid) as session:
            await session.execute(
                text(
                    "UPDATE payment_collection_requests SET status = 'failed', "
                    "failure_reason = :reason, updated_at = now() "
                    "WHERE cooperative_id = :cid AND id = :id"
                ),
                {"reason": str(exc), "cid": cid, "id": request_id},
            )
            await append_audit(
                session,
                cooperative_id=cid,
                actor_user_id=actor_user_id,
                role=role,
                action="payment_collection_request_failed",
                entity_type="payment_collection_request",
                entity_id=str(request_id),
                summary={"purpose": purpose, "amount_kobo": amount_kobo},
                channel=audit_channel,
                ip=ip,
            )
        if isinstance(exc, ProviderDownError):
            raise ProviderUnavailable(str(exc)) from exc
        if isinstance(exc, ProviderRejectedError):
            raise ProviderFailed(str(exc)) from exc
        raise ProviderFailed(str(exc)) from exc

    async with transaction(cid) as session:
        await session.execute(
            text(
                """UPDATE payment_collection_requests
                      SET status = 'open', account_number = :account_number,
                          account_name = :account_name, bank_name = :bank_name,
                          checkout_url = :checkout_url,
                          provider_account_expires_at = :account_expires,
                          failure_reason = NULL, updated_at = now()
                    WHERE cooperative_id = :cid AND id = :id"""
            ),
            {
                "account_number": channel.account_number,
                "account_name": channel.account_name,
                "bank_name": channel.bank_name,
                "checkout_url": channel.checkout_url,
                "account_expires": channel.expires_at,
                "cid": cid,
                "id": request_id,
            },
        )
        effective_expiry = expires_at
        if channel.expires_at is not None and channel.expires_at < effective_expiry:
            effective_expiry = channel.expires_at
        if notify_member:
            await enqueue_collection_pay_details(
                session,
                cooperative_id=cid,
                member_id=member_id,
                request_id=request_id,
                payload={
                    "request_id": str(request_id),
                    "purpose": purpose,
                    "amount_kobo": amount_kobo,
                    "bank_name": channel.bank_name,
                    "account_number": channel.account_number,
                    "account_name": channel.account_name,
                    "expires_at": effective_expiry.astimezone(UTC).isoformat(),
                },
            )
        await append_audit(
            session,
            cooperative_id=cid,
            actor_user_id=actor_user_id,
            role=role,
            action="payment_collection_request_created",
            entity_type="payment_collection_request",
            entity_id=str(request_id),
            summary={
                "purpose": purpose,
                "amount_kobo": amount_kobo,
                "member_id": str(member_id),
                "channel": "bank_transfer",
            },
            channel=audit_channel,
            ip=ip,
        )
        row = await _fetch(session, cid, request_id)
        return _request_dict(row)


async def list_collection_requests(current: CurrentSession) -> list[dict[str, Any]]:
    _role(current, _READ_ROLES)
    cid = current.cooperative_id
    async with transaction(cid) as session:
        rows = (
            (
                await session.execute(
                    text(_SELECT + " ORDER BY r.created_at DESC, r.id DESC LIMIT 100"),
                    {"cid": cid},
                )
            )
            .mappings()
            .all()
        )
        return [_request_dict(row) for row in rows]


async def get_collection_request(current: CurrentSession, request_id: uuid.UUID) -> dict[str, Any]:
    _role(current, _READ_ROLES)
    cid = current.cooperative_id
    async with transaction(cid) as session:
        row = await _fetch(session, cid, request_id)
        if row is None:
            raise NotFound("Collection request not found")
        return _request_dict(row)
