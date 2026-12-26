"""Paystack adapter: signature verify/parsing (unit 1) + Charge API (unit 3).

This is the only module that calls Paystack over HTTP. The secret key is
passed in by the caller, sent only in the Authorization header, and never
logged or included in error messages. No retries: the collection request
reference makes a caller retry idempotent at Paystack.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from app.domains.payments.providers import (
    CollectionChannel,
    ProviderBadResponseError,
    ProviderDownError,
    ProviderEvent,
    ProviderRejectedError,
    ProviderSettlement,
    ProviderTransaction,
    UnsupportedProviderEvent,
    WebhookSignatureError,
)

logger = logging.getLogger(__name__)


def _kobo(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Paystack {field} amount must be integer kobo")
    return value


def _subaccount_code(data: Mapping[str, Any]) -> str | None:
    subaccount = data.get("subaccount")
    if isinstance(subaccount, Mapping):
        code = subaccount.get("subaccount_code")
        if isinstance(code, str) and code.strip():
            return code.strip()
    if isinstance(subaccount, str) and subaccount.strip():
        return subaccount.strip()
    code = data.get("subaccount_code")
    return code.strip() if isinstance(code, str) and code.strip() else None


def _safe_provider_message(response: httpx.Response, secret_key: str) -> str | None:
    """Paystack's own ``message`` from a 4xx body, safe to log and return.

    Truncated to 200 chars; the secret key is redacted if it ever appears.
    Headers and the rest of the body are never included.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, str) or not message.strip():
        return None
    cleaned = message.strip().replace(secret_key, "[redacted]")[:200]
    return cleaned or None


def _paid_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class PaystackProvider:
    provider_code = "paystack"

    def __init__(
        self,
        *,
        secret_key: str,
        base_url: str = "https://api.paystack.co",
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not secret_key:
            raise ValueError("Paystack secret key is required")
        self._secret_key = secret_key
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def verify_and_parse_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> ProviderEvent | UnsupportedProviderEvent:
        if not signature:
            raise WebhookSignatureError("Missing Paystack webhook signature")
        expected = hmac.new(self._secret_key.encode(), raw_body, hashlib.sha512).hexdigest()
        if not hmac.compare_digest(expected, signature.strip().lower()):
            raise WebhookSignatureError("Invalid Paystack webhook signature")
        digest = hashlib.sha256(raw_body).digest()
        try:
            payload = json.loads(raw_body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Paystack webhook body is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("Paystack webhook body must be a JSON object")
        event_type = payload.get("event")
        if not isinstance(event_type, str) or not event_type:
            raise ValueError("Paystack webhook event type is missing")
        if event_type != "charge.success":
            raw_data = payload.get("data")
            data_map: Mapping[str, Any] = raw_data if isinstance(raw_data, Mapping) else {}
            raw_reference = data_map.get("reference")
            return UnsupportedProviderEvent(
                provider_code=self.provider_code,
                event_type=event_type,
                raw_payload_hash=digest,
                provider_reference=(
                    raw_reference.strip()
                    if isinstance(raw_reference, str) and raw_reference.strip()
                    else None
                ),
                subaccount_code=_subaccount_code(data_map),
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ValueError("Paystack charge.success data is missing")
        reference = data.get("reference")
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("Paystack charge reference is missing")
        gross = _kobo(data.get("amount"), "gross")
        if gross <= 0:
            raise ValueError("Paystack gross amount must be positive kobo")
        fee = _kobo(data.get("fees", 0), "fee")
        if fee < 0 or fee > gross:
            raise ValueError("Paystack fee amount is out of range")
        channel = data.get("channel")
        status = data.get("status")
        return ProviderEvent(
            provider_code=self.provider_code,
            event_type=event_type,
            provider_reference=reference.strip(),
            status=status if isinstance(status, str) and status else "success",
            gross_kobo=gross,
            fee_kobo=fee,
            net_kobo=gross - fee,
            channel=channel if isinstance(channel, str) and channel else None,
            paid_at=_paid_at(data.get("paid_at")),
            raw_payload_hash=digest,
            subaccount_code=_subaccount_code(data),
        )

    async def create_collection_channel(
        self,
        *,
        cooperative_id: uuid.UUID,
        member_id: uuid.UUID,
        purpose: str,
        amount_kobo: int,
        reference: str,
        channel: str = "card",
        metadata: Mapping[str, Any] | None = None,
        email: str | None = None,
        subaccount_code: str | None = None,
        expires_at: datetime | None = None,
    ) -> CollectionChannel:
        """Create a temporary pay-with-transfer account via POST /charge.

        Paystack caps the temporary account expiry at 8 hours, so the
        account expiry sent here is capped even when the collection
        request itself lives for 24 hours.
        """
        if channel != "bank_transfer":
            raise ProviderRejectedError(
                "Paystack collection creation supports bank transfer only in this unit"
            )
        if not email or not email.strip():
            raise ProviderRejectedError("Member has no email address; add one first")
        if amount_kobo <= 0:
            raise ProviderRejectedError("Collection amount must be positive kobo")
        # Paystack enforces 15 minutes to 8 hours for the temporary
        # account; clamp inside that window (a minute under the cap, so
        # transit time cannot push it past 8 hours at Paystack).
        now = datetime.now(UTC)
        account_expires_at = expires_at
        if account_expires_at is not None and account_expires_at.tzinfo is None:
            account_expires_at = account_expires_at.replace(tzinfo=UTC)
        cap = now + timedelta(hours=8) - timedelta(minutes=1)
        floor = now + timedelta(minutes=15)
        if account_expires_at is None or account_expires_at > cap:
            account_expires_at = cap
        elif account_expires_at < floor:
            account_expires_at = floor
        # Only fields Paystack accepts for a bank-transfer charge, in the
        # accepted types: integer kobo amount, top-level subaccount code,
        # ISO 8601 UTC expiry. No metadata: the ids live on our row.
        _ = (cooperative_id, member_id, purpose, metadata)
        payload: dict[str, Any] = {
            "email": email.strip(),
            "amount": amount_kobo,
            "reference": reference,
            "bank_transfer": {
                "account_expires_at": account_expires_at.astimezone(UTC).strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z"
                )
            },
        }
        if subaccount_code:
            payload["subaccount"] = subaccount_code
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    "/charge",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self._secret_key}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.TimeoutException as exc:
            raise ProviderDownError("Paystack request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderDownError("Paystack is unavailable") from exc
        if response.status_code >= 500:
            raise ProviderDownError("Paystack is unavailable")
        if response.status_code >= 400:
            reason = _safe_provider_message(response, self._secret_key)
            logger.warning(
                "Paystack charge rejected: status=%s message=%s",
                response.status_code,
                reason or "(no message)",
            )
            if reason:
                raise ProviderRejectedError(f"Paystack rejected the collection request: {reason}")
            raise ProviderRejectedError("Paystack rejected the collection request")
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderBadResponseError("Paystack returned an unreadable response") from exc
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or body.get("status") is not True:
            raise ProviderBadResponseError("Paystack returned an incomplete response")
        bank = data.get("bank")
        bank_name = bank.get("name") if isinstance(bank, Mapping) else None
        account_number = data.get("account_number")
        account_name = data.get("account_name")
        returned_reference = data.get("reference")
        if (
            not isinstance(account_number, str)
            or not account_number.strip()
            or not isinstance(bank_name, str)
            or not bank_name.strip()
            or returned_reference != reference
        ):
            raise ProviderBadResponseError("Paystack returned incomplete account details")
        return CollectionChannel(
            provider_code=self.provider_code,
            channel="bank_transfer",
            reference=reference,
            account_number=account_number.strip(),
            account_name=account_name.strip() if isinstance(account_name, str) else None,
            bank_name=bank_name.strip(),
            expires_at=_paid_at(data.get("account_expires_at")) or account_expires_at,
        )

    async def fetch_transaction(self, reference: str) -> ProviderTransaction:
        raise NotImplementedError("Paystack transaction fetch is a later delivery unit")

    async def list_settlements(self, *, since: date) -> list[ProviderSettlement]:
        raise NotImplementedError("Paystack settlement listing is delivery unit 5")
