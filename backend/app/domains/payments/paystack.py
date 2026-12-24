"""Paystack adapter, pure parts only (unit 1): signature verify + parsing.

No HTTP calls and no secrets in code; the secret key is passed in by the
caller. HTTP collection/settlement calls land in later delivery units.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from app.domains.payments.providers import (
    CollectionChannel,
    ProviderEvent,
    ProviderSettlement,
    ProviderTransaction,
    UnsupportedProviderEvent,
    WebhookSignatureError,
)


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


def _paid_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class PaystackProvider:
    provider_code = "paystack"

    def __init__(self, *, secret_key: str) -> None:
        if not secret_key:
            raise ValueError("Paystack secret key is required")
        self._secret_key = secret_key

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
    ) -> CollectionChannel:
        raise NotImplementedError("Paystack collection creation is delivery unit 3")

    async def fetch_transaction(self, reference: str) -> ProviderTransaction:
        raise NotImplementedError("Paystack transaction fetch is a later delivery unit")

    async def list_settlements(self, *, since: date) -> list[ProviderSettlement]:
        raise NotImplementedError("Paystack settlement listing is delivery unit 5")
