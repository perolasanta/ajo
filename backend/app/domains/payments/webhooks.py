"""Paystack webhook inbox processing (delivery unit 2).

The endpoint verifies the signature on the raw body before anything in the
payload is trusted. Tenant resolution follows the existing pre-tenant pattern:
active cooperative ids come from the non-sensitive ``tenant_directory``, then
each candidate is checked inside its own RLS tenant transaction for a matching
provider sub-account or collection reference. All financial writes for a
resolved cooperative happen in one tenant transaction as the restricted
``ajo_app`` role. Nothing here posts to the ledger or confirms a payment.
"""

from __future__ import annotations

import hmac
import json
import secrets
import uuid
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import connection, transaction
from app.core.errors import Conflict
from app.core.security import hash_password
from app.domains.audit.service import append_audit
from app.domains.payments import service as payments_service
from app.domains.payments.paystack import PaystackProvider
from app.domains.payments.providers import ProviderEvent, UnsupportedProviderEvent

SYSTEM_USER_EMAIL = "system@ajo.invalid"
_WAT = ZoneInfo("Africa/Lagos")


async def _active_cooperative_ids() -> list[uuid.UUID]:
    async with connection() as db_connection:
        result = await db_connection.execute(
            text(
                "SELECT cooperative_id FROM tenant_directory "
                "WHERE status='active' ORDER BY cooperative_id"
            )
        )
        return [uuid.UUID(str(value)) for value in result.scalars().all()]


async def _resolve_cooperative(
    *, subaccount_code: str | None, reference: str | None
) -> uuid.UUID | None:
    """Resolve the tenant by sub-account first, then by collection reference.

    A sub-account match is authoritative: a reference belonging to another
    cooperative is then simply unknown inside the resolved tenant, so a
    webhook for cooperative A can never create data in cooperative B. When
    the sub-account is unknown but the reference is known, the reference's
    cooperative is used so the event can be stored there as unmatched.
    """
    reference_match: uuid.UUID | None = None
    for cooperative_id in await _active_cooperative_ids():
        async with transaction(cooperative_id) as session:
            if subaccount_code:
                account = await session.scalar(
                    text(
                        "SELECT id FROM payment_provider_accounts "
                        "WHERE cooperative_id=:cid AND provider='paystack' "
                        "AND subaccount_code=:code AND status='active'"
                    ),
                    {"cid": cooperative_id, "code": subaccount_code},
                )
                if account is not None:
                    return cooperative_id
            if reference and reference_match is None:
                request = await session.scalar(
                    text(
                        "SELECT id FROM payment_collection_requests "
                        "WHERE cooperative_id=:cid AND provider='paystack' "
                        "AND reference=:reference"
                    ),
                    {"cid": cooperative_id, "reference": reference},
                )
                if request is not None:
                    reference_match = cooperative_id
    return reference_match


async def _ensure_system_user(session: AsyncSession, cooperative_id: uuid.UUID) -> uuid.UUID:
    """Return the per-cooperative system recorder, creating it once if needed.

    The system user is disabled and holds no roles, so it can never log in or
    confirm its own payments; any officer/treasurer may confirm instead.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33303))"),
        {"key": f"{cooperative_id}:paystack-system-user"},
    )
    existing = await session.scalar(
        text("SELECT id FROM users WHERE cooperative_id=:cid AND lower(email)=:email"),
        {"cid": cooperative_id, "email": SYSTEM_USER_EMAIL},
    )
    if existing is not None:
        return uuid.UUID(str(existing))
    user_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO users(id,cooperative_id,email,password_hash,status,full_name) "
            "VALUES(:id,:cid,:email,:password_hash,'disabled','System')"
        ),
        {
            "id": user_id,
            "cid": cooperative_id,
            "email": SYSTEM_USER_EMAIL,
            "password_hash": hash_password(secrets.token_urlsafe(32)),
        },
    )
    return user_id


async def _audit_event(
    session: AsyncSession,
    *,
    cooperative_id: uuid.UUID,
    event_id: uuid.UUID,
    action: str,
    event_type: str,
    processing_status: str,
    actor_user_id: uuid.UUID | None = None,
    ip: str | None = None,
) -> None:
    await append_audit(
        session,
        cooperative_id=cooperative_id,
        actor_user_id=actor_user_id,
        role=None,
        action=action,
        entity_type="payment_provider_event",
        entity_id=str(event_id),
        summary={"event_type": event_type, "status": processing_status},
        channel="paystack_webhook",
        ip=ip,
    )


def _received_on(event: ProviderEvent) -> date:
    if event.paid_at is not None:
        paid_at = event.paid_at
        if paid_at.tzinfo is None:
            paid_at = paid_at.replace(tzinfo=UTC)
        return paid_at.astimezone(_WAT).date()
    return datetime.now(_WAT).date()


def _payment_channel(event: ProviderEvent, request_channel: str) -> str:
    if request_channel == "virtual_account" or event.channel in {
        "virtual_account",
        "dedicated_nuban",
    }:
        return "virtual_account"
    return "paystack"


async def process_paystack_webhook(
    *, raw_body: bytes, signature: str | None, secret_key: str, ip: str | None = None
) -> str:
    """Verify and process one Paystack delivery; returns the outcome label."""
    parsed = PaystackProvider(secret_key=secret_key).verify_and_parse_webhook(
        raw_body=raw_body, signature=signature
    )
    payload: dict[str, Any] = json.loads(raw_body)
    if isinstance(parsed, UnsupportedProviderEvent):
        reference = parsed.provider_reference
        subaccount_code = parsed.subaccount_code
    else:
        reference = parsed.provider_reference
        subaccount_code = parsed.subaccount_code

    cooperative_id = await _resolve_cooperative(
        subaccount_code=subaccount_code, reference=reference
    )
    if cooperative_id is None:
        # No tenant can be resolved, and provider events are tenant-scoped
        # rows, so there is nowhere safe to store this delivery. Acknowledge
        # it so Paystack stops retrying; nothing is created anywhere.
        return "unmatched_no_tenant" if isinstance(parsed, ProviderEvent) else "ignored"

    async with transaction(cooperative_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33304))"),
            {"key": f"{cooperative_id}:paystack-webhook:{parsed.idempotency_key}"},
        )
        event_id = uuid.uuid4()
        inserted = await session.scalar(
            text(
                """INSERT INTO payment_provider_events (
                    id,cooperative_id,provider,event_type,provider_reference,
                    raw_payload_hash,payload,idempotency_key,signature_valid,
                    processing_status)
                    VALUES(:id,:cid,'paystack',:event_type,:reference,:hash,
                    CAST(:payload AS jsonb),:key,true,'received')
                    ON CONFLICT (cooperative_id,provider,idempotency_key) DO NOTHING
                    RETURNING id"""
            ),
            {
                "id": event_id,
                "cid": cooperative_id,
                "event_type": parsed.event_type,
                "reference": reference,
                "hash": parsed.raw_payload_hash,
                "payload": json.dumps(payload, separators=(",", ":")),
                "key": parsed.idempotency_key,
            },
        )
        if inserted is None:
            existing = (
                (
                    await session.execute(
                        text(
                            "SELECT raw_payload_hash,processing_status "
                            "FROM payment_provider_events WHERE cooperative_id=:cid "
                            "AND provider='paystack' AND idempotency_key=:key"
                        ),
                        {"cid": cooperative_id, "key": parsed.idempotency_key},
                    )
                )
                .mappings()
                .one()
            )
            if not hmac.compare_digest(
                bytes(existing["raw_payload_hash"]), parsed.raw_payload_hash
            ):
                raise Conflict("Webhook idempotency key was reused with a different payload")
            return "duplicate"

        await _audit_event(
            session,
            cooperative_id=cooperative_id,
            event_id=event_id,
            action="payment_provider_event_received",
            event_type=parsed.event_type,
            processing_status="received",
            ip=ip,
        )

        if isinstance(parsed, UnsupportedProviderEvent):
            await session.execute(
                text(
                    "UPDATE payment_provider_events SET processing_status='ignored',"
                    "processed_at=now() WHERE cooperative_id=:cid AND id=:id"
                ),
                {"cid": cooperative_id, "id": event_id},
            )
            await _audit_event(
                session,
                cooperative_id=cooperative_id,
                event_id=event_id,
                action="payment_provider_event_ignored",
                event_type=parsed.event_type,
                processing_status="ignored",
                ip=ip,
            )
            return "ignored"

        request = (
            (
                await session.execute(
                    text(
                        """SELECT id,member_id,purpose,loan_id,expected_amount_kobo,
                        channel,status FROM payment_collection_requests
                        WHERE cooperative_id=:cid AND provider='paystack'
                        AND reference=:reference FOR UPDATE"""
                    ),
                    {"cid": cooperative_id, "reference": parsed.provider_reference},
                )
            )
            .mappings()
            .one_or_none()
        )
        subaccount_matches = True
        if parsed.subaccount_code:
            account = await session.scalar(
                text(
                    "SELECT id FROM payment_provider_accounts "
                    "WHERE cooperative_id=:cid AND provider='paystack' "
                    "AND subaccount_code=:code AND status='active'"
                ),
                {"cid": cooperative_id, "code": parsed.subaccount_code},
            )
            subaccount_matches = account is not None

        if request is None or request["status"] != "open" or not subaccount_matches:
            await session.execute(
                text(
                    "UPDATE payment_provider_events SET processing_status='unmatched',"
                    "processed_at=now() WHERE cooperative_id=:cid AND id=:id"
                ),
                {"cid": cooperative_id, "id": event_id},
            )
            await _audit_event(
                session,
                cooperative_id=cooperative_id,
                event_id=event_id,
                action="payment_provider_event_unmatched",
                event_type=parsed.event_type,
                processing_status="unmatched",
                ip=ip,
            )
            return "unmatched"

        expected = int(request["expected_amount_kobo"])
        mismatch_reason = None
        if parsed.gross_kobo != expected:
            mismatch_reason = (
                f"Amount mismatch: expected {expected} kobo, "
                f"received {parsed.gross_kobo} kobo; held pending for review"
            )
        system_user_id = await _ensure_system_user(session, cooperative_id)
        payment_id = await payments_service.record_provider_pending_payment(
            session,
            cooperative_id=cooperative_id,
            system_user_id=system_user_id,
            member_id=request["member_id"],
            channel=_payment_channel(parsed, str(request["channel"])),
            purpose=str(request["purpose"]),
            loan_id=request["loan_id"],
            amount_kobo=parsed.gross_kobo,
            fee_kobo=parsed.fee_kobo,
            gross_amount_kobo=parsed.gross_kobo,
            net_amount_kobo=parsed.net_kobo,
            provider_reference=parsed.provider_reference,
            provider_event_id=event_id,
            received_on=_received_on(parsed),
            idempotency_key=parsed.idempotency_key,
            mismatch_reason=mismatch_reason,
            ip=ip,
            collection_request_id=request["id"],
        )
        await session.execute(
            text(
                "UPDATE payment_provider_events SET processing_status='matched',"
                "payment_id=:payment_id,processed_at=now() "
                "WHERE cooperative_id=:cid AND id=:id"
            ),
            {"cid": cooperative_id, "id": event_id, "payment_id": payment_id},
        )
        request_status = "part_paid" if parsed.gross_kobo < expected else "paid"
        updated = await session.scalar(
            text(
                "UPDATE payment_collection_requests SET status=:status,"
                "payment_id=:payment_id,paid_amount_kobo=:paid,updated_at=now() "
                "WHERE cooperative_id=:cid AND id=:id RETURNING id"
            ),
            {
                "status": request_status,
                "cid": cooperative_id,
                "id": request["id"],
                "payment_id": payment_id,
                "paid": parsed.gross_kobo,
            },
        )
        if updated is None:
            raise RuntimeError("Collection request status update touched no rows")
        await _audit_event(
            session,
            cooperative_id=cooperative_id,
            event_id=event_id,
            action="payment_provider_event_matched",
            event_type=parsed.event_type,
            processing_status="matched",
            actor_user_id=system_user_id,
            ip=ip,
        )
        return "matched"
