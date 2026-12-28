"""Tenant-scoped provider-neutral payment inbox operations."""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import date
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import transaction
from app.core.errors import Conflict, Forbidden, NotFound
from app.domains.audit.service import append_audit
from app.domains.auth.display_names import staff_actor_display_name
from app.domains.auth.service import CurrentSession
from app.domains.members.service import record_contribution
from app.domains.notifications import eligibility
from app.domains.notifications.outbox import (
    enqueue_action_notifications_safely,
    enqueue_member_payment_outcome,
)
from app.domains.payments.cash_rules import (
    CASH_BANKING_POLICY_LATERAL_SQL,
    CASH_OVERDUE_PREDICATE_SQL,
)
from app.domains.payments.providers import MANUAL_PROVIDER
from app.domains.repayments.service import post_repayment

_PAYMENT_READ_ROLES = {"officer", "treasurer", "admin", "auditor"}
_PAYMENT_WRITE_ROLES = {"officer", "treasurer"}

_PAYMENT_LIST_QUERY = text(
    """WITH payment_action_candidates AS (
        __PAYMENT_ACTION_CANDIDATES__
    ), filtered AS (
        SELECT p.id, p.member_id, m.member_no, m.full_name AS member_name,
               p.loan_id, loan_product.name AS loan_name, p.purpose,
               p.amount_kobo, p.channel, p.status, p.recorded_at, p.received_on,
               p.receipt_no, p.recorded_by, p.rejected_reason, p.mismatch_reason,
               recorder.full_name AS recorder_full_name,
               (recorder.id IS NOT NULL) AS recorder_exists,
               candidate.event_type AS action_event_type,
               candidate.entity_id AS action_entity_id,
               candidate.excluded_user_ids AS action_excluded_user_ids
          FROM payments p
          JOIN members m ON m.cooperative_id=p.cooperative_id AND m.id=p.member_id
          LEFT JOIN loans loan
            ON loan.cooperative_id=p.cooperative_id AND loan.id=p.loan_id
          LEFT JOIN loan_products loan_product
            ON loan_product.cooperative_id=loan.cooperative_id
           AND loan_product.id=loan.product_id
          LEFT JOIN users recorder
            ON recorder.cooperative_id=p.cooperative_id AND recorder.id=p.recorded_by
          LEFT JOIN payment_action_candidates candidate ON candidate.entity_id=p.id
         WHERE p.cooperative_id=:cooperative_id
           AND (CAST(:status AS text) IS NULL OR p.status=CAST(:status AS text))
           AND (CAST(:channel AS text) IS NULL OR p.channel=CAST(:channel AS text))
           AND (CAST(:purpose AS text) IS NULL OR p.purpose=CAST(:purpose AS text))
           AND (CAST(:member_id AS uuid) IS NULL OR p.member_id=CAST(:member_id AS uuid))
           AND (NOT :mine OR p.recorded_by=:user_id)
           AND (NOT :action_needed OR (
                candidate.event_type=ANY(CAST(:action_event_types AS text[]))
                AND NOT (:user_id=ANY(COALESCE(
                    candidate.excluded_user_ids, ARRAY[]::uuid[]))))
           )
    ), page AS (
        SELECT * FROM filtered
         ORDER BY recorded_at DESC, id DESC
         LIMIT :page_size OFFSET :offset
    ), total AS (
        SELECT count(*) AS total FROM filtered
    )
    SELECT page.*, total.total
      FROM total LEFT JOIN page ON true
      ORDER BY page.recorded_at DESC NULLS LAST, page.id DESC NULLS LAST""".replace(
        "__PAYMENT_ACTION_CANDIDATES__", eligibility.payment_action_candidates_sql()
    )  # noqa: S608 - candidate SQL is built only from fixed action constants.
)


def _role(current: CurrentSession, allowed: set[str]) -> str:
    role = next((item for item in current.roles if item in allowed), None)
    if role is None:
        raise Forbidden("This role cannot perform the payment action")
    return role


def _decision_flags(
    current: CurrentSession,
    *,
    excluded_user_ids: Any,
    recorded_by: uuid.UUID,
) -> dict[str, Any]:
    """Project the shared payment-confirmation eligibility for the current user.

    The candidate query (eligibility.PAYMENT_CONFIRMATION) already excludes
    the recorder and the creator of a linked staff collection request; a
    member-started request has no creator, so nobody is excluded for it.
    The UI renders Confirm/Reject from these flags only.
    """
    excluded = set(excluded_user_ids or ())
    can_decide = current.user_id in eligibility.eligible_recipients_for_action(
        eligibility.PAYMENT_CONFIRMATION,
        excluded_user_ids=excluded,
        roles_by_user={current.user_id: set(current.roles)},
    )
    reason: str | None = None
    if not can_decide and current.user_id in excluded:
        if current.user_id == recorded_by:
            reason = "You recorded this; another person must confirm."
        else:
            reason = "You created the request for this payment; another person must confirm."
    return {
        "can_confirm": can_decide,
        "can_reject": can_decide,
        "cannot_decide_reason": reason,
    }


def _payment_dict(row: Any) -> dict[str, Any]:
    fields = (
        "id",
        "member_id",
        "loan_id",
        "channel",
        "provider",
        "provider_reference",
        "purpose",
        "amount_kobo",
        "fee_kobo",
        "fee_bearer",
        "status",
        "recorded_by",
        "recorded_at",
        "received_on",
        "confirmed_by",
        "confirmed_at",
        "rejected_reason",
        "mismatch_reason",
        "receipt_no",
        "ledger_entry_id",
    )
    result = {field: row[field] for field in fields}
    for field in ("id", "member_id", "loan_id", "recorded_by", "confirmed_by", "ledger_entry_id"):
        if result.get(field) is not None:
            result[field] = str(result[field])
    return result


async def _request_hash(session: AsyncSession, payload: dict[str, Any]) -> bytes:
    result = await session.scalar(
        text("SELECT canonical_request_hash(CAST(:payload AS jsonb))"),
        {"payload": json.dumps(payload, separators=(",", ":"))},
    )
    if result is None:
        raise RuntimeError("Could not calculate payment request hash")
    return bytes(result)


async def _next_receipt_no(session: AsyncSession, cooperative_id: uuid.UUID) -> int:
    value = await session.scalar(
        text("""INSERT INTO payment_receipt_counters (cooperative_id,last_receipt_no)
            VALUES(:cid,1)
            ON CONFLICT (cooperative_id) DO UPDATE
              SET last_receipt_no=payment_receipt_counters.last_receipt_no+1
            RETURNING last_receipt_no"""),
        {"cid": cooperative_id},
    )
    if value is None:
        raise RuntimeError("Could not allocate a payment receipt number")
    return int(value)


async def record_payment(
    current: CurrentSession,
    *,
    member_id: uuid.UUID,
    channel: str,
    purpose: str,
    amount_kobo: int,
    provider: str,
    provider_reference: str | None,
    received_on: date,
    idempotency_key: str,
    loan_id: uuid.UUID | None = None,
    fee_kobo: int = 0,
    fee_bearer: str = "member",
    reason: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    actor_role = _role(current, _PAYMENT_WRITE_ROLES)
    if channel not in {"cash", "bank_transfer"}:
        raise ValueError("Manual provider supports cash and bank transfers only")
    if provider != MANUAL_PROVIDER.provider_code:
        raise ValueError("Unknown manual payment provider")
    reference = MANUAL_PROVIDER.normalize_reference(channel, provider_reference)
    if purpose not in {"savings", "shares", "dues", "loan_repayment"}:
        raise ValueError("Payment purpose is invalid")
    if amount_kobo <= 0 or fee_kobo < 0 or fee_bearer not in {"member", "cooperative"}:
        raise ValueError("Payment amount or fee is invalid")
    if (purpose == "loan_repayment") != (loan_id is not None):
        raise ValueError("Loan repayments require a loan; other purposes must not include one")
    if not idempotency_key.strip():
        raise ValueError("Idempotency key is required")

    cid = current.cooperative_id
    request_payload = {
        "operation": "payment_record",
        "member_id": str(member_id),
        "channel": channel,
        "purpose": purpose,
        "amount_kobo": amount_kobo,
        "provider": provider,
        "provider_reference": reference,
        "received_on": received_on.isoformat(),
        "loan_id": str(loan_id) if loan_id else None,
        "fee_kobo": fee_kobo,
        "fee_bearer": fee_bearer,
        "reason": reason.strip() if reason and reason.strip() else None,
    }
    async with transaction(cid) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33301))"),
            {"key": f"{cid}:payment-record:{idempotency_key}"},
        )
        request_hash = await _request_hash(session, request_payload)
        existing = (
            (
                await session.execute(
                    text("""SELECT id,request_hash,status,receipt_no,ledger_entry_id,member_id,
                    loan_id,channel,purpose,amount_kobo,fee_kobo,fee_bearer,provider,
                    provider_reference,recorded_by,recorded_at,received_on,confirmed_by,
                    confirmed_at,rejected_reason,mismatch_reason FROM payments
                    WHERE cooperative_id=:cid AND idempotency_key=:key"""),
                    {"cid": cid, "key": idempotency_key},
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if not hmac.compare_digest(bytes(existing["request_hash"]), request_hash):
                raise Conflict("Idempotency key was reused with a different payload")
            return _payment_dict(existing)

        member_exists = await session.scalar(
            text("SELECT EXISTS(SELECT 1 FROM members WHERE cooperative_id=:cid AND id=:mid)"),
            {"cid": cid, "mid": member_id},
        )
        if not member_exists:
            raise NotFound("Member not found")
        if purpose == "loan_repayment":
            loan = (
                (
                    await session.execute(
                        text("""SELECT member_id,status,deductions_paused FROM loans
                        WHERE cooperative_id=:cid AND id=:loan"""),
                        {"cid": cid, "loan": loan_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if loan is None or loan["member_id"] != member_id:
                raise NotFound("Loan for member not found")
            if (
                loan["status"] == "disputed" or loan["deductions_paused"]
            ) and actor_role != "treasurer":
                raise Forbidden("Only a treasurer may record a disputed or paused loan repayment")
            if (loan["status"] == "disputed" or loan["deductions_paused"]) and not (
                reason and reason.strip()
            ):
                raise Conflict("A reason is required for a disputed or paused loan repayment")
        if reference is not None:
            duplicate = await session.scalar(
                text("""SELECT id FROM payments WHERE cooperative_id=:cid
                    AND channel=:channel AND provider_reference=:reference"""),
                {"cid": cid, "channel": channel, "reference": reference},
            )
            if duplicate is not None:
                raise Conflict("A payment with this bank reference already exists")

        payment_id = uuid.uuid4()
        receipt_no = await _next_receipt_no(session, cid) if channel == "cash" else None
        status = "received" if channel == "cash" else "pending"
        try:
            async with session.begin_nested():
                await session.execute(
                    text("""INSERT INTO payments (
                        cooperative_id,id,member_id,channel,provider,provider_reference,purpose,
                        loan_id,amount_kobo,fee_kobo,fee_bearer,status,recorded_by,received_on,
                        receipt_no,idempotency_key,request_hash)
                        VALUES(:cid,:id,:member,:channel,:provider,:reference,:purpose,
                        :loan,:amount,:fee,:fee_bearer,:status,:actor,:received,:receipt,:key,:hash)"""),
                    {
                        "cid": cid,
                        "id": payment_id,
                        "member": member_id,
                        "channel": channel,
                        "provider": provider,
                        "reference": reference,
                        "purpose": purpose,
                        "loan": loan_id,
                        "amount": amount_kobo,
                        "fee": fee_kobo,
                        "fee_bearer": fee_bearer,
                        "status": status,
                        "actor": current.user_id,
                        "received": received_on,
                        "receipt": receipt_no,
                        "key": idempotency_key,
                        "hash": request_hash,
                    },
                )
        except IntegrityError as exc:
            if reference:
                raise Conflict("A payment with this bank reference already exists") from exc
            raise

        await append_audit(
            session,
            cooperative_id=cid,
            actor_user_id=current.user_id,
            action="payment_cash_received" if channel == "cash" else "payment_transfer_recorded",
            entity_type="payment",
            entity_id=str(payment_id),
            role=actor_role,
            summary={"amount_kobo": amount_kobo, "member_id": str(member_id), "purpose": purpose},
            channel="api",
            ip=ip,
        )
        if channel == "cash":
            await enqueue_action_notifications_safely(
                session, cid, eligibility.CASH_DEPOSIT, payment_id
            )
        else:
            await enqueue_action_notifications_safely(
                session, cid, eligibility.PAYMENT_CONFIRMATION, payment_id
            )
        if channel == "cash":
            ledger_entry_id = await _post_confirmed_payment(
                session,
                current,
                {
                    "id": payment_id,
                    "member_id": member_id,
                    "loan_id": loan_id,
                    "purpose": purpose,
                    "amount_kobo": amount_kobo,
                    "provider_reference": reference or "cash",
                    "received_on": received_on,
                    "channel": channel,
                },
                reason=reason,
                ip=ip,
            )
            await session.execute(
                text(
                    "UPDATE payments SET ledger_entry_id=:entry WHERE cooperative_id=:cid AND id=:id"
                ),
                {"cid": cid, "id": payment_id, "entry": ledger_entry_id},
            )
        row = (
            (
                await session.execute(
                    text("SELECT * FROM payments WHERE cooperative_id=:cid AND id=:id"),
                    {"cid": cid, "id": payment_id},
                )
            )
            .mappings()
            .one()
        )
        return _payment_dict(row)


async def record_provider_pending_payment(
    session: AsyncSession,
    *,
    cooperative_id: uuid.UUID,
    system_user_id: uuid.UUID,
    member_id: uuid.UUID,
    channel: str,
    purpose: str,
    loan_id: uuid.UUID | None,
    amount_kobo: int,
    fee_kobo: int,
    gross_amount_kobo: int,
    net_amount_kobo: int,
    provider_reference: str,
    provider_event_id: uuid.UUID,
    received_on: date,
    idempotency_key: str,
    mismatch_reason: str | None = None,
    ip: str | None = None,
    collection_request_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create one pending provider payment inside the caller's tenant transaction.

    This is the webhook path into the payments inbox. It never posts to the
    ledger and never confirms; ``confirm_payment`` remains the only path from
    a pending provider payment to the ledger, by a different officer/treasurer.
    When ``collection_request_id`` is given, the request is linked to the new
    payment before the confirmation alert is enqueued, so the shared
    eligibility SQL can exclude the request's creator (a maker of the
    payment) from that alert.
    """
    if channel not in {"paystack", "virtual_account"}:
        raise ValueError("Provider payment channel is invalid")
    if purpose not in {"savings", "shares", "dues", "loan_repayment"}:
        raise ValueError("Payment purpose is invalid")
    if amount_kobo <= 0 or gross_amount_kobo <= 0 or fee_kobo < 0 or net_amount_kobo < 0:
        raise ValueError("Payment amount or fee is invalid")
    if (purpose == "loan_repayment") != (loan_id is not None):
        raise ValueError("Loan repayments require a loan; other purposes must not include one")
    request_hash = await _request_hash(
        session,
        {
            "operation": "provider_payment_record",
            "member_id": str(member_id),
            "channel": channel,
            "purpose": purpose,
            "amount_kobo": amount_kobo,
            "provider": "paystack",
            "provider_reference": provider_reference,
            "provider_event_id": str(provider_event_id),
            "received_on": received_on.isoformat(),
            "loan_id": str(loan_id) if loan_id else None,
            "fee_kobo": fee_kobo,
            "gross_amount_kobo": gross_amount_kobo,
            "net_amount_kobo": net_amount_kobo,
            "mismatch_reason": mismatch_reason,
        },
    )
    payment_id = uuid.uuid4()
    await session.execute(
        text(
            """INSERT INTO payments (
                cooperative_id,id,member_id,channel,provider,provider_reference,purpose,
                loan_id,amount_kobo,fee_kobo,fee_bearer,status,recorded_by,received_on,
                idempotency_key,request_hash,provider_event_id,gross_amount_kobo,
                net_amount_kobo,mismatch_reason)
                VALUES(:cid,:id,:member,:channel,'paystack',:reference,:purpose,
                :loan,:amount,:fee,'member','pending',:actor,:received,
                :key,:hash,:event_id,:gross,:net,:mismatch)"""
        ),
        {
            "cid": cooperative_id,
            "id": payment_id,
            "member": member_id,
            "channel": channel,
            "reference": provider_reference,
            "purpose": purpose,
            "loan": loan_id,
            "amount": amount_kobo,
            "fee": fee_kobo,
            "actor": system_user_id,
            "received": received_on,
            "key": idempotency_key,
            "hash": request_hash,
            "event_id": provider_event_id,
            "gross": gross_amount_kobo,
            "net": net_amount_kobo,
            "mismatch": mismatch_reason,
        },
    )
    await append_audit(
        session,
        cooperative_id=cooperative_id,
        actor_user_id=system_user_id,
        action="payment_created",
        entity_type="payment",
        entity_id=str(payment_id),
        role=None,
        summary={
            "status": "pending",
            "channel": channel,
            "mismatch": mismatch_reason is not None,
        },
        channel="paystack_webhook",
        ip=ip,
    )
    if collection_request_id is not None:
        linked = await session.scalar(
            text(
                """UPDATE payment_collection_requests SET payment_id=:payment_id,
                   updated_at=now()
                   WHERE cooperative_id=:cid AND id=:id AND payment_id IS NULL
                   RETURNING id"""
            ),
            {"cid": cooperative_id, "id": collection_request_id, "payment_id": payment_id},
        )
        if linked is None:
            raise RuntimeError("Collection request link touched no rows")
    await enqueue_action_notifications_safely(
        session, cooperative_id, eligibility.PAYMENT_CONFIRMATION, payment_id
    )
    if mismatch_reason is not None:
        # Over/underpayment stays pending for review; tell the member we
        # received it, without the expected amount or mismatch reason.
        await enqueue_member_payment_outcome(
            session,
            cooperative_id=cooperative_id,
            member_id=member_id,
            payment_id=payment_id,
            outcome="held",
            amount_kobo=amount_kobo,
        )
    return payment_id


async def _replay_action(
    session: AsyncSession,
    *,
    cooperative_id: uuid.UUID,
    idempotency_key: str,
    payload_hash: bytes,
) -> dict[str, Any] | None:
    existing = (
        (
            await session.execute(
                text("""SELECT request_hash,result_payload FROM payment_action_idempotency
                WHERE cooperative_id=:cid AND idempotency_key=:key"""),
                {"cid": cooperative_id, "key": idempotency_key},
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is None:
        return None
    if not hmac.compare_digest(bytes(existing["request_hash"]), payload_hash):
        raise Conflict("Idempotency key was reused with a different payload")
    return dict(existing["result_payload"])


async def _post_confirmed_payment(
    session: AsyncSession,
    current: CurrentSession,
    payment: Any,
    *,
    reason: str | None,
    ip: str | None,
) -> uuid.UUID:
    payment_id = payment["id"]
    source = payment["channel"]
    funding_account_code = "cash_on_hand" if source == "cash" else "bank"
    posting_key = f"payment:{payment_id}:post"
    if payment["purpose"] == "loan_repayment":
        repayment_id = await post_repayment(
            current,
            loan_id=payment["loan_id"],
            member_id=payment["member_id"],
            amount_kobo=int(payment["amount_kobo"]),
            source=source,
            received_on=payment["received_on"],
            reference=payment["provider_reference"],
            idempotency_key=posting_key,
            ip=ip,
            reason=reason,
            db_session=session,
            funding_account_code=funding_account_code,
        )
        entry_id = await session.scalar(
            text("SELECT journal_entry_id FROM repayments WHERE cooperative_id=:cid AND id=:id"),
            {"cid": current.cooperative_id, "id": repayment_id},
        )
        if entry_id is None:
            raise RuntimeError("Repayment posting did not produce a ledger entry")
        return uuid.UUID(str(entry_id))
    return await record_contribution(
        current,
        payment["member_id"],
        payment["purpose"],
        int(payment["amount_kobo"]),
        posting_key,
        effective_date=payment["received_on"],
        reference=payment["provider_reference"],
        payment_method=source,
        db_session=session,
        funding_account_code=funding_account_code,
    )


async def _decide_payment(
    current: CurrentSession,
    payment_id: uuid.UUID,
    idempotency_key: str,
    *,
    action: str,
    reason: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    role = _role(current, _PAYMENT_WRITE_ROLES)
    normalized_reason = reason.strip() if reason and reason.strip() else None
    if action == "reject" and normalized_reason is None:
        raise ValueError("A rejection reason is required")
    if not idempotency_key.strip():
        raise ValueError("Idempotency key is required")
    cid = current.cooperative_id
    payload = {
        "operation": f"payment_{action}",
        "payment_id": str(payment_id),
        "reason": normalized_reason,
    }
    async with transaction(cid) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33302))"),
            {"key": f"{cid}:payment-action:{idempotency_key}"},
        )
        payload_hash = await _request_hash(session, payload)
        replay = await _replay_action(
            session,
            cooperative_id=cid,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
        )
        if replay is not None:
            return replay
        payment = (
            (
                await session.execute(
                    text("""SELECT id,member_id,loan_id,channel,purpose,amount_kobo,provider_reference,
                    status,recorded_by,received_on,receipt_no FROM payments
                    WHERE cooperative_id=:cid AND id=:id FOR UPDATE"""),
                    {"cid": cid, "id": payment_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if payment is None:
            raise NotFound("Payment not found")
        if payment["status"] != "pending":
            raise Conflict("Payment is no longer awaiting a decision")
        if payment["recorded_by"] == current.user_id:
            raise Conflict("A different user must decide a payment")
        # Maker-checker is per person: the creator of the linked collection
        # request is a maker of this payment even though the webhook recorded
        # it under the system user, so they must not decide it either.
        request_creator = await session.scalar(
            text(
                """SELECT 1 FROM payment_collection_requests
                    WHERE cooperative_id=:cid AND payment_id=:id AND created_by=:actor"""
            ),
            {"cid": cid, "id": payment_id, "actor": current.user_id},
        )
        if request_creator is not None:
            raise Conflict("A different user must decide a payment")

        ledger_entry_id: uuid.UUID | None = None
        receipt_no = payment["receipt_no"]
        if action == "confirm":
            if payment["purpose"] == "loan_repayment":
                loan = (
                    (
                        await session.execute(
                            text(
                                "SELECT status,deductions_paused FROM loans WHERE cooperative_id=:cid AND id=:id"
                            ),
                            {"cid": cid, "id": payment["loan_id"]},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if loan is None:
                    raise NotFound("Loan not found")
                if loan["status"] == "disputed" or loan["deductions_paused"]:
                    if role != "treasurer":
                        raise Forbidden(
                            "Only a treasurer may confirm a disputed or paused loan repayment"
                        )
                    if normalized_reason is None:
                        raise Conflict(
                            "A reason is required for a disputed or paused loan repayment"
                        )
            ledger_entry_id = await _post_confirmed_payment(
                session, current, payment, reason=normalized_reason, ip=ip
            )
            if receipt_no is None:
                receipt_no = await _next_receipt_no(session, cid)
            status = "confirmed"
            audit_action = "payment_transfer_confirmed"
            await session.execute(
                text("""UPDATE payments SET status='confirmed',confirmed_by=:actor,
                    confirmed_at=now(),ledger_entry_id=:entry,receipt_no=:receipt_no
                    WHERE cooperative_id=:cid AND id=:id"""),
                {
                    "cid": cid,
                    "id": payment_id,
                    "actor": current.user_id,
                    "entry": ledger_entry_id,
                    "receipt_no": receipt_no,
                },
            )
        else:
            status = "rejected"
            audit_action = "payment_transfer_rejected"
            await session.execute(
                text("""UPDATE payments SET status='rejected',confirmed_by=:actor,
                    confirmed_at=now(),rejected_reason=:reason
                    WHERE cooperative_id=:cid AND id=:id"""),
                {
                    "cid": cid,
                    "id": payment_id,
                    "actor": current.user_id,
                    "reason": normalized_reason,
                },
            )
        if payment["channel"] in {"paystack", "virtual_account"}:
            # Tell the member what happened, in the same transaction as the
            # decision. Other channels keep their existing behaviour.
            await enqueue_member_payment_outcome(
                session,
                cooperative_id=cid,
                member_id=payment["member_id"],
                payment_id=payment_id,
                outcome="confirmed" if action == "confirm" else "rejected",
                amount_kobo=int(payment["amount_kobo"]) if action == "confirm" else None,
                purpose=str(payment["purpose"]) if action == "confirm" else None,
            )
        result = {
            "id": str(payment_id),
            "status": status,
            "ledger_entry_id": str(ledger_entry_id) if ledger_entry_id else None,
            "receipt_no": receipt_no,
        }
        await session.execute(
            text("""INSERT INTO payment_action_idempotency
                (cooperative_id,payment_id,action,idempotency_key,request_hash,result_payload)
                VALUES(:cid,:id,:action,:key,:hash,CAST(:result AS jsonb))"""),
            {
                "cid": cid,
                "id": payment_id,
                "action": action,
                "key": idempotency_key,
                "hash": payload_hash,
                "result": json.dumps(result),
            },
        )
        await append_audit(
            session,
            cooperative_id=cid,
            actor_user_id=current.user_id,
            action=audit_action,
            entity_type="payment",
            entity_id=str(payment_id),
            role=role,
            summary={"reason": normalized_reason} if normalized_reason else {},
            channel="api",
            ip=ip,
        )
        return result


async def confirm_payment(
    current: CurrentSession,
    payment_id: uuid.UUID,
    idempotency_key: str,
    *,
    reason: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    return await _decide_payment(
        current,
        payment_id,
        idempotency_key,
        action="confirm",
        reason=reason,
        ip=ip,
    )


async def reject_payment(
    current: CurrentSession,
    payment_id: uuid.UUID,
    reason: str,
    idempotency_key: str,
    *,
    ip: str | None = None,
) -> dict[str, Any]:
    return await _decide_payment(
        current,
        payment_id,
        idempotency_key,
        action="reject",
        reason=reason,
        ip=ip,
    )


async def get_payment(current: CurrentSession, payment_id: uuid.UUID) -> dict[str, Any]:
    _role(current, _PAYMENT_READ_ROLES)
    async with transaction(current.cooperative_id) as session:
        row = (
            (
                await session.execute(
                    text("""SELECT p.id,p.cooperative_id,p.member_id,p.channel,p.provider,p.provider_reference,
                               p.purpose,p.loan_id,p.amount_kobo,p.fee_kobo,p.fee_bearer,p.status,
                               p.recorded_by,p.recorded_at,p.received_on,p.confirmed_by,p.confirmed_at,
                               p.rejected_reason,p.mismatch_reason,p.receipt_no,p.ledger_entry_id,p.idempotency_key,p.request_hash,
                               m.full_name AS member_name,m.member_no,
                               recorder.full_name AS recorder_full_name,
                               (recorder.id IS NOT NULL) AS recorder_exists
                        FROM payments p JOIN members m
                          ON m.cooperative_id=p.cooperative_id AND m.id=p.member_id
                        LEFT JOIN users recorder ON recorder.cooperative_id=p.cooperative_id
                                                 AND recorder.id=p.recorded_by
                        WHERE p.cooperative_id=:cid AND p.id=:id"""),
                    {"cid": current.cooperative_id, "id": payment_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFound("Payment not found")
        payment = _payment_dict(row)
        payment["member_name"] = row["member_name"]
        payment["member_no"] = row["member_no"]
        payment["recorded_by_name"] = staff_actor_display_name(
            row["recorder_full_name"],
            None,
            user_exists=bool(row["recorder_exists"]),
            include_email=False,
        )
        candidates = await eligibility.get_action_candidates(
            session,
            current.cooperative_id,
            eligibility.PAYMENT_CONFIRMATION,
            entity_id=payment_id,
        )
        if candidates:
            payment.update(
                _decision_flags(
                    current,
                    excluded_user_ids=candidates[0]["excluded_user_ids"],
                    recorded_by=row["recorded_by"],
                )
            )
            availability = await eligibility.candidate_rows_have_eligible_recipients(
                session,
                current.cooperative_id,
                [
                    {
                        "event_type": eligibility.PAYMENT_CONFIRMATION,
                        "entity_id": payment_id,
                        "excluded_user_ids": candidates[0]["excluded_user_ids"],
                    }
                ],
            )
            payment["no_eligible_confirmer"] = not availability.get(
                (eligibility.PAYMENT_CONFIRMATION, payment_id), False
            )
        else:
            payment.update(
                {
                    "can_confirm": False,
                    "can_reject": False,
                    "cannot_decide_reason": None,
                    "no_eligible_confirmer": False,
                }
            )
        return payment


async def list_payments(
    current: CurrentSession,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
    channel: str | None = None,
    purpose: str | None = None,
    member_id: uuid.UUID | None = None,
    mine: bool = False,
    action: str | None = None,
) -> dict[str, Any]:
    _role(current, _PAYMENT_READ_ROLES)
    if page < 1 or not 1 <= page_size <= 100:
        raise ValueError("Page must be positive and page size must be between 1 and 100")
    if action not in {None, "needed"}:
        raise ValueError("Unsupported payment list action filter")

    roles = set(current.roles)
    eligible_action_types = eligibility.eligible_action_types_for_user(
        current.user_id, roles, eligibility.PAYMENT_ACTION_TYPES
    )
    async with transaction(current.cooperative_id) as session:
        result = await session.execute(
            _PAYMENT_LIST_QUERY,
            {
                "cooperative_id": current.cooperative_id,
                "entity_id": None,
                "status": status,
                "channel": channel,
                "purpose": purpose,
                "member_id": member_id,
                "mine": mine,
                "action_needed": action == "needed",
                "action_event_types": list(eligible_action_types),
                "user_id": current.user_id,
                "page_size": page_size,
                "offset": (page - 1) * page_size,
            },
        )
        result_rows = list(result.mappings().all())
        recipient_availability = await eligibility.candidate_rows_have_eligible_recipients(
            session,
            current.cooperative_id,
            [
                {
                    "event_type": row["action_event_type"],
                    "entity_id": row["action_entity_id"],
                    "excluded_user_ids": row["action_excluded_user_ids"],
                }
                for row in result_rows
                if row["action_event_type"] is not None
            ],
        )

    total = int(result_rows[0]["total"]) if result_rows else 0
    rows = [row for row in result_rows if row["id"] is not None]
    if action == "needed":
        candidate_rows = [
            {
                "event_type": row["action_event_type"],
                "entity_id": row["action_entity_id"],
                "excluded_user_ids": row["action_excluded_user_ids"],
            }
            for row in rows
            if row["action_event_type"] is not None
        ]
        eligible_ids_by_action = eligibility.action_entity_ids_for_candidate_rows(
            candidate_rows, current.user_id, roles
        )
        eligible_ids = {entity_id for ids in eligible_ids_by_action.values() for entity_id in ids}
        rows = [row for row in rows if row["id"] in eligible_ids]

    items = []
    for row in rows:
        items.append(
            {
                "id": str(row["id"]),
                "member_id": str(row["member_id"]),
                "member_no": row["member_no"],
                "member_name": row["member_name"],
                "loan_id": str(row["loan_id"]) if row["loan_id"] is not None else None,
                "loan_name": row["loan_name"],
                "purpose": row["purpose"],
                "amount_kobo": int(row["amount_kobo"]),
                "channel": row["channel"],
                "status": row["status"],
                "recorded_by_name": staff_actor_display_name(
                    row["recorder_full_name"],
                    None,
                    user_exists=bool(row["recorder_exists"]),
                    include_email=False,
                ),
                "recorded_by": str(row["recorded_by"]),
                "rejected_reason": row["rejected_reason"],
                "mismatch_reason": row["mismatch_reason"],
                "recorded_at": row["recorded_at"],
                "received_on": row["received_on"],
                "receipt_no": row["receipt_no"],
                "no_eligible_confirmer": (
                    row["action_event_type"] in eligibility.PAYMENT_ACTION_TYPES
                    and not recipient_availability.get(
                        (row["action_event_type"], row["action_entity_id"]), False
                    )
                ),
                **(
                    _decision_flags(
                        current,
                        excluded_user_ids=row["action_excluded_user_ids"],
                        recorded_by=row["recorded_by"],
                    )
                    if row["action_event_type"] == eligibility.PAYMENT_CONFIRMATION
                    else {
                        "can_confirm": False,
                        "can_reject": False,
                        "cannot_decide_reason": None,
                    }
                ),
            }
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def cash_on_hand_balance(cooperative_id: uuid.UUID) -> int:
    async with transaction(cooperative_id) as session:
        balance = await session.scalar(
            text("""SELECT coalesce(sum(lines.debit_kobo-lines.credit_kobo),0)::bigint
                FROM journal_lines lines JOIN accounts accounts
                  ON accounts.cooperative_id=lines.cooperative_id
                 AND accounts.id=lines.account_id
                WHERE lines.cooperative_id=:cid AND accounts.code='cash_on_hand'"""),
            {"cid": cooperative_id},
        )
        return int(balance or 0)


async def cash_on_hand_summary(current: CurrentSession) -> dict[str, Any]:
    _role(current, {"treasurer", "admin", "auditor"})
    async with transaction(current.cooperative_id) as session:
        result = await session.execute(
            text("""WITH cash_balance AS (
                    SELECT coalesce(sum(lines.debit_kobo-lines.credit_kobo),0)::bigint
                             AS ledger_balance_kobo
                      FROM journal_lines lines JOIN accounts accounts
                        ON accounts.cooperative_id=lines.cooperative_id
                       AND accounts.id=lines.account_id
                     WHERE lines.cooperative_id=:cid AND accounts.code='cash_on_hand'
                ), officer_cash AS (
                    SELECT p.recorded_by AS user_id,
                           coalesce(sum(p.amount_kobo),0)::bigint AS amount_kobo,
                           min(p.received_on) AS oldest_received_on,
                           ((now() AT TIME ZONE 'Africa/Lagos')::date-min(p.received_on))::int
                             AS oldest_age_days
                      FROM payments p
                     WHERE p.cooperative_id=:cid AND p.channel='cash' AND p.status='received'
                     GROUP BY p.recorded_by
                )
                SELECT cash_balance.ledger_balance_kobo, officer_cash.user_id,
                       users.full_name, (users.id IS NOT NULL) AS user_exists,
                       officer_cash.amount_kobo, officer_cash.oldest_age_days
                  FROM cash_balance
                  LEFT JOIN officer_cash ON true
                  LEFT JOIN users ON users.cooperative_id=:cid
                                 AND users.id=officer_cash.user_id
                 ORDER BY users.full_name NULLS LAST, officer_cash.user_id"""),
            {"cid": current.cooperative_id},
        )
        rows = list(result.mappings().all())
    officers = []
    for row in rows:
        if row["user_id"] is None:
            continue
        officers.append(
            {
                "user_id": str(row["user_id"]),
                "display_name": staff_actor_display_name(
                    row["full_name"],
                    None,
                    user_exists=bool(row["user_exists"]),
                    include_email=False,
                ),
                "amount_kobo": int(row["amount_kobo"]),
                "oldest_age_days": int(row["oldest_age_days"]),
            }
        )
    ledger_balance = int(rows[0]["ledger_balance_kobo"]) if rows else 0
    officer_total = sum(cast(int, row["amount_kobo"]) for row in officers)
    return {
        "ledger_balance_kobo": ledger_balance,
        "officers": officers,
        "unallocated_kobo": ledger_balance - officer_total,
    }


async def list_cash_awaiting_deposit(current: CurrentSession) -> list[dict[str, Any]]:
    _role(current, _PAYMENT_READ_ROLES)
    async with transaction(current.cooperative_id) as session:
        result = await session.execute(
            text(
                f"""SELECT p.id,p.member_id,m.member_no,m.full_name AS member_name,
                    p.receipt_no,p.purpose,p.amount_kobo,p.provider_reference,
                    p.received_on,p.recorded_at,p.recorded_by,
                    recorder.full_name AS recorder_full_name,
                    (recorder.id IS NOT NULL) AS recorder_exists,
                    COALESCE(policy.cash_banking_days,2) AS cash_banking_days,
                    ((now() AT TIME ZONE 'Africa/Lagos')::date-p.received_on)::int AS age_days,
                    {CASH_OVERDUE_PREDICATE_SQL} AS overdue
                  FROM payments p
                  JOIN members m ON m.cooperative_id=p.cooperative_id AND m.id=p.member_id
                  LEFT JOIN users recorder ON recorder.cooperative_id=p.cooperative_id
                                           AND recorder.id=p.recorded_by
                  {CASH_BANKING_POLICY_LATERAL_SQL}
                 WHERE p.cooperative_id=:cid AND p.channel='cash' AND p.status='received'
                 ORDER BY p.received_on,p.recorded_at,p.id"""  # noqa: S608 - shared SQL fragments are module constants.
            ),
            {"cid": current.cooperative_id, "as_of_date": None},
        )
        rows = []
        result_rows = list(result.mappings().all())
        recipient_availability = await eligibility.candidate_rows_have_eligible_recipients(
            session,
            current.cooperative_id,
            [
                {
                    "event_type": eligibility.CASH_DEPOSIT,
                    "entity_id": row["id"],
                    "excluded_user_ids": [row["recorded_by"]],
                }
                for row in result_rows
            ],
        )
        for row in result_rows:
            item = dict(row)
            for field in ("id", "member_id", "recorded_by"):
                item[field] = str(item[field])
            item["recorded_by_name"] = staff_actor_display_name(
                item.pop("recorder_full_name"),
                None,
                user_exists=bool(item.pop("recorder_exists")),
                include_email=False,
            )
            item["no_eligible_confirmer"] = not recipient_availability.get(
                (eligibility.CASH_DEPOSIT, row["id"]), False
            )
            rows.append(item)
        return rows


async def get_overdue_cash_receipts(
    session: AsyncSession,
    cooperative_id: uuid.UUID,
    as_of_date: date | None = None,
) -> list[dict[str, Any]]:
    """Return only the IDs and recorders of overdue, still-unbanked cash receipts."""
    result = await session.execute(
        text(
            f"""SELECT p.id,p.recorded_by
              FROM payments p
              {CASH_BANKING_POLICY_LATERAL_SQL}
             WHERE p.cooperative_id=:cid AND p.channel='cash' AND p.status='received'
               AND {CASH_OVERDUE_PREDICATE_SQL}
             ORDER BY p.id"""  # noqa: S608 - shared SQL fragments are module constants.
        ),
        {"cid": cooperative_id, "as_of_date": as_of_date},
    )
    return [dict(row) for row in result.mappings().all()]


async def record_cash_deposit(
    current: CurrentSession,
    *,
    slip_reference: str,
    deposited_on: date,
    payment_ids: list[uuid.UUID],
    idempotency_key: str,
    ip: str | None = None,
) -> dict[str, Any]:
    role = _role(current, {"treasurer"})
    slip = slip_reference.strip()
    if not slip or len(slip) > 160:
        raise ValueError("Bank deposit slip reference must be 1–160 characters")
    if not idempotency_key.strip():
        raise ValueError("Idempotency key is required")
    if not payment_ids:
        raise ValueError("Select at least one cash receipt")
    if len(payment_ids) != len(set(payment_ids)):
        raise Conflict("A cash receipt cannot be included twice in one deposit")

    cid = current.cooperative_id
    ordered_ids = sorted(payment_ids, key=str)
    payload = {
        "operation": "cash_deposit_confirm",
        "slip_reference": slip,
        "deposited_on": deposited_on.isoformat(),
        "payment_ids": [str(payment_id) for payment_id in ordered_ids],
    }
    async with transaction(cid) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33303))"),
            {"key": f"{cid}:cash-deposit-key:{idempotency_key}"},
        )
        request_hash = await _request_hash(session, payload)
        existing = (
            (
                await session.execute(
                    text("""SELECT id,request_hash,amount_kobo,ledger_entry_id
                    FROM cash_deposits WHERE cooperative_id=:cid AND idempotency_key=:key"""),
                    {"cid": cid, "key": idempotency_key},
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if not hmac.compare_digest(bytes(existing["request_hash"]), request_hash):
                raise Conflict("Idempotency key was reused with a different payload")
            return {
                "id": str(existing["id"]),
                "status": "banked",
                "slip_reference": slip,
                "deposited_on": deposited_on,
                "amount_kobo": int(existing["amount_kobo"]),
                "payment_ids": [str(payment_id) for payment_id in ordered_ids],
                "ledger_entry_id": str(existing["ledger_entry_id"]),
            }

        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 33304))"),
            {"key": f"{cid}:cash-deposit-slip:{slip}"},
        )
        duplicate_slip = await session.scalar(
            text("SELECT id FROM cash_deposits WHERE cooperative_id=:cid AND slip_reference=:slip"),
            {"cid": cid, "slip": slip},
        )
        if duplicate_slip is not None:
            raise Conflict("A deposit with this slip reference already exists")

        rows = (
            (
                await session.execute(
                    text("""SELECT id,recorded_by,received_on,amount_kobo,status
                    FROM payments WHERE cooperative_id=:cid AND id=ANY(:ids)
                    ORDER BY id FOR UPDATE"""),
                    {"cid": cid, "ids": ordered_ids},
                )
            )
            .mappings()
            .all()
        )
        if len(rows) != len(ordered_ids):
            raise NotFound("One or more cash receipts were not found")
        if any(row["status"] != "received" for row in rows):
            raise Conflict("Only cash receipts awaiting deposit can be banked")
        if any(row["recorded_by"] == current.user_id for row in rows):
            raise Conflict(
                "The treasurer confirming a deposit must differ from every receipt recorder"
            )
        if any(row["received_on"] > deposited_on for row in rows):
            raise Conflict("Deposit date cannot be earlier than a cash receipt date")
        amount_kobo = sum(int(row["amount_kobo"]) for row in rows)
        if amount_kobo <= 0:
            raise Conflict("Cash deposit amount must be greater than zero")
        cash_balance = await session.scalar(
            text("""SELECT coalesce(sum(lines.debit_kobo-lines.credit_kobo),0)::bigint
                FROM journal_lines lines JOIN accounts accounts
                  ON accounts.cooperative_id=lines.cooperative_id
                 AND accounts.id=lines.account_id
                WHERE lines.cooperative_id=:cid AND accounts.code='cash_on_hand'"""),
            {"cid": cid},
        )
        if int(cash_balance or 0) < amount_kobo:
            raise Conflict("Selected receipts exceed the cash-on-hand ledger balance")

        account_rows = (
            (
                await session.execute(
                    text(
                        "SELECT code,id FROM accounts WHERE cooperative_id=:cid AND code=ANY(:codes)"
                    ),
                    {"cid": cid, "codes": ["bank", "cash_on_hand"]},
                )
            )
            .mappings()
            .all()
        )
        account_ids = {row["code"]: row["id"] for row in account_rows}
        if set(account_ids) != {"bank", "cash_on_hand"}:
            raise Conflict("Required cash deposit ledger accounts are not configured")

        deposit_id = uuid.uuid4()
        lines = [
            {
                "account_id": str(account_ids["bank"]),
                "debit_kobo": amount_kobo,
                "credit_kobo": 0,
            },
            {
                "account_id": str(account_ids["cash_on_hand"]),
                "debit_kobo": 0,
                "credit_kobo": amount_kobo,
            },
        ]
        entry_id = await session.scalar(
            text("""SELECT post_journal_entry_with_payload(
                :cid,:date,'cash_deposit',:source,'Cash bank deposit',:actor,:key,
                CAST(:lines AS jsonb),CAST(:payload AS jsonb),NULL)"""),
            {
                "cid": cid,
                "date": deposited_on,
                "source": deposit_id,
                "actor": current.user_id,
                "key": f"cash-deposit:{deposit_id}",
                "lines": json.dumps(lines),
                "payload": json.dumps(payload, separators=(",", ":")),
            },
        )
        if entry_id is None:
            raise RuntimeError("Cash deposit did not produce a ledger entry")
        await session.execute(
            text("""INSERT INTO cash_deposits
                (cooperative_id,id,slip_reference,deposited_on,amount_kobo,confirmed_by,
                 ledger_entry_id,idempotency_key,request_hash)
                VALUES(:cid,:id,:slip,:date,:amount,:actor,:entry,:key,:hash)"""),
            {
                "cid": cid,
                "id": deposit_id,
                "slip": slip,
                "date": deposited_on,
                "amount": amount_kobo,
                "actor": current.user_id,
                "entry": entry_id,
                "key": idempotency_key,
                "hash": request_hash,
            },
        )
        for payment_id in ordered_ids:
            await session.execute(
                text("""INSERT INTO cash_deposit_receipts
                    (cooperative_id,deposit_id,payment_id) VALUES(:cid,:deposit,:payment)"""),
                {"cid": cid, "deposit": deposit_id, "payment": payment_id},
            )
        await session.execute(
            text("""UPDATE payments SET status='banked',confirmed_by=:actor,confirmed_at=now()
                WHERE cooperative_id=:cid AND id=ANY(:ids)"""),
            {"cid": cid, "actor": current.user_id, "ids": ordered_ids},
        )
        await append_audit(
            session,
            cooperative_id=cid,
            actor_user_id=current.user_id,
            action="cash_deposit_confirmed",
            entity_type="cash_deposit",
            entity_id=str(deposit_id),
            role=role,
            summary={
                "amount_kobo": amount_kobo,
                "receipt_count": len(ordered_ids),
                "slip_reference": slip,
            },
            channel="api",
            ip=ip,
        )
        return {
            "id": str(deposit_id),
            "status": "banked",
            "slip_reference": slip,
            "deposited_on": deposited_on,
            "amount_kobo": amount_kobo,
            "payment_ids": [str(payment_id) for payment_id in ordered_ids],
            "ledger_entry_id": str(entry_id),
        }
