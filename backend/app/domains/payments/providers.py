"""Provider-neutral interfaces for recording externally initiated payments.

Manual cash/bank-transfer recording plus the collection port from
docs/design/paystack-payments.md section b. Adapters (Paystack first) live
beside this module; the domain service consumes only these normalised types.
Money is integer kobo everywhere, never float.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

COLLECTION_CHANNELS = frozenset({"card", "bank_transfer", "virtual_account"})


class WebhookSignatureError(ValueError):
    """Webhook signature missing or invalid; nothing in the payload is trusted."""


class CollectionProviderError(Exception):
    """Typed provider failure; messages never contain secrets or payloads."""


class ProviderDownError(CollectionProviderError):
    """Provider unreachable, timed out, or returned 5xx."""


class ProviderRejectedError(CollectionProviderError):
    """Provider rejected the request (4xx or invalid input)."""


class ProviderBadResponseError(CollectionProviderError):
    """Provider response could not be understood or was incomplete."""


@dataclass(frozen=True)
class CollectionChannel:
    """Where the member pays: a checkout URL or virtual-account details."""

    provider_code: str
    channel: str
    reference: str
    checkout_url: str | None = None
    account_number: str | None = None
    account_name: str | None = None
    bank_name: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class ProviderEvent:
    """Normalised, signature-verified provider webhook event."""

    provider_code: str
    event_type: str
    provider_reference: str
    status: str
    gross_kobo: int
    fee_kobo: int
    net_kobo: int
    channel: str | None
    paid_at: datetime | None
    raw_payload_hash: bytes
    subaccount_code: str | None = None

    @property
    def idempotency_key(self) -> str:
        return f"{self.provider_code}:{self.provider_reference}:{self.event_type}"


@dataclass(frozen=True)
class UnsupportedProviderEvent:
    """Verified webhook whose event type this unit does not handle yet."""

    provider_code: str
    event_type: str
    raw_payload_hash: bytes
    provider_reference: str | None = None
    subaccount_code: str | None = None

    @property
    def idempotency_key(self) -> str:
        reference = self.provider_reference or self.raw_payload_hash.hex()
        return f"{self.provider_code}:{reference}:{self.event_type}"


@dataclass(frozen=True)
class ProviderTransaction:
    provider_code: str
    provider_reference: str
    status: str
    gross_kobo: int
    fee_kobo: int
    net_kobo: int
    channel: str | None
    paid_at: datetime | None


@dataclass(frozen=True)
class ProviderSettlement:
    provider_code: str
    settlement_reference: str
    amount_kobo: int
    settled_on: date
    status: str


class CollectionProvider(Protocol):
    """Port every collection adapter (Paystack, virtual accounts) implements."""

    @property
    def provider_code(self) -> str: ...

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
    ) -> CollectionChannel: ...

    def verify_and_parse_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> ProviderEvent | UnsupportedProviderEvent: ...

    async def fetch_transaction(self, reference: str) -> ProviderTransaction: ...

    async def list_settlements(self, *, since: date) -> list[ProviderSettlement]: ...


class PaymentProvider(Protocol):
    """Validate and normalize the reference for a supported payment channel."""

    @property
    def provider_code(self) -> str: ...

    def normalize_reference(self, channel: str, reference: str | None) -> str | None: ...


class ManualProvider:
    """Manual staff-entered cash and bank-transfer payment references."""

    provider_code = "manual"
    _SUPPORTED_CHANNELS = frozenset({"cash", "bank_transfer"})

    def normalize_reference(self, channel: str, reference: str | None) -> str | None:
        if channel not in self._SUPPORTED_CHANNELS:
            raise ValueError("Manual provider supports cash and bank transfers only")
        normalized = (reference or "").strip()
        if channel == "cash":
            return normalized or None
        if not normalized:
            raise ValueError("Bank transfer reference is required")
        if len(normalized) > 160:
            raise ValueError("Bank transfer reference is too long")
        return normalized


MANUAL_PROVIDER: PaymentProvider = ManualProvider()


@dataclass
class FakeProvider:
    """In-memory CollectionProvider for tests; no network, no secrets."""

    provider_code: str = "fake"
    fee_kobo: int = 0
    transactions: dict[str, ProviderTransaction] = field(default_factory=dict)
    settlements: list[ProviderSettlement] = field(default_factory=list)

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
        if channel not in COLLECTION_CHANNELS:
            raise ValueError(f"Unsupported collection channel: {channel}")
        if amount_kobo <= 0:
            raise ValueError("Collection amount must be positive kobo")
        self.transactions[reference] = ProviderTransaction(
            provider_code=self.provider_code,
            provider_reference=reference,
            status="pending",
            gross_kobo=amount_kobo,
            fee_kobo=self.fee_kobo,
            net_kobo=amount_kobo - self.fee_kobo,
            channel=channel,
            paid_at=None,
        )
        if channel in {"virtual_account", "bank_transfer"}:
            return CollectionChannel(
                provider_code=self.provider_code,
                channel=channel,
                reference=reference,
                account_number="0000000000",
                account_name="Fake Cooperative",
                bank_name="Fake Bank",
                expires_at=expires_at,
            )
        return CollectionChannel(
            provider_code=self.provider_code,
            channel=channel,
            reference=reference,
            checkout_url=f"https://fake.invalid/checkout/{reference}",
        )

    def verify_and_parse_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> ProviderEvent | UnsupportedProviderEvent:
        if signature != "fake-valid":
            raise WebhookSignatureError("Invalid fake webhook signature")
        payload = json.loads(raw_body)
        digest = hashlib.sha256(raw_body).digest()
        if payload.get("event") != "charge.success":
            return UnsupportedProviderEvent(
                provider_code=self.provider_code,
                event_type=str(payload.get("event", "")),
                raw_payload_hash=digest,
            )
        data = payload["data"]
        gross = int(data["amount"])
        fee = int(data.get("fees", 0))
        return ProviderEvent(
            provider_code=self.provider_code,
            event_type="charge.success",
            provider_reference=str(data["reference"]),
            status=str(data.get("status", "success")),
            gross_kobo=gross,
            fee_kobo=fee,
            net_kobo=gross - fee,
            channel=data.get("channel"),
            paid_at=None,
            raw_payload_hash=digest,
        )

    async def fetch_transaction(self, reference: str) -> ProviderTransaction:
        return self.transactions[reference]

    async def list_settlements(self, *, since: date) -> list[ProviderSettlement]:
        return [s for s in self.settlements if s.settled_on >= since]
