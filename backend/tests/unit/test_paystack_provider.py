"""Paystack webhook signature verification and payload parsing (pure, no DB)."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.domains.payments.paystack import PaystackProvider
from app.domains.payments.providers import (
    FakeProvider,
    ProviderEvent,
    UnsupportedProviderEvent,
    WebhookSignatureError,
)

pytestmark = pytest.mark.unit

SECRET = "sk_test_unit_only_not_a_real_key"


def _body(event: str = "charge.success", **data: object) -> bytes:
    payload = {
        "event": event,
        "data": {
            "reference": "ajo-ref-1",
            "amount": 500_000,
            "fees": 7_500,
            "channel": "card",
            "status": "success",
            "paid_at": "2026-12-24T10:15:30.000Z",
            **data,
        },
    }
    return json.dumps(payload).encode()


def _sign(body: bytes, key: str = SECRET) -> str:
    return hmac.new(key.encode(), body, hashlib.sha512).hexdigest()


def test_valid_signature_parses_charge_success() -> None:
    body = _body()
    event = PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
        raw_body=body, signature=_sign(body)
    )
    assert isinstance(event, ProviderEvent)
    assert event.provider_code == "paystack"
    assert event.provider_reference == "ajo-ref-1"
    assert event.gross_kobo == 500_000
    assert event.fee_kobo == 7_500
    assert event.net_kobo == 492_500
    assert event.channel == "card"
    assert event.paid_at == datetime(2026, 12, 24, 10, 15, 30, tzinfo=UTC)
    assert event.raw_payload_hash == hashlib.sha256(body).digest()
    assert event.idempotency_key == "paystack:ajo-ref-1:charge.success"


def test_wrong_key_signature_is_rejected() -> None:
    body = _body()
    with pytest.raises(WebhookSignatureError):
        PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
            raw_body=body, signature=_sign(body, key="sk_test_wrong")
        )


def test_tampered_body_is_rejected() -> None:
    body = _body()
    signature = _sign(body)
    with pytest.raises(WebhookSignatureError):
        PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
            raw_body=_body(amount=999_999), signature=signature
        )


@pytest.mark.parametrize("signature", [None, ""])
def test_missing_signature_is_rejected(signature: str | None) -> None:
    with pytest.raises(WebhookSignatureError):
        PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
            raw_body=_body(), signature=signature
        )


def test_unknown_event_is_typed_unsupported() -> None:
    body = _body(event="transfer.success")
    event = PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
        raw_body=body, signature=_sign(body)
    )
    assert isinstance(event, UnsupportedProviderEvent)
    assert event.event_type == "transfer.success"
    assert event.raw_payload_hash == hashlib.sha256(body).digest()


@pytest.mark.parametrize("amount", [0, -100, "500000", 5000.5, True, None])
def test_bad_amount_is_rejected(amount: object) -> None:
    body = _body(amount=amount)
    with pytest.raises(ValueError, match="amount"):
        PaystackProvider(secret_key=SECRET).verify_and_parse_webhook(
            raw_body=body, signature=_sign(body)
        )


async def test_fake_provider_round_trip() -> None:
    fake = FakeProvider(fee_kobo=100)
    channel = await fake.create_collection_channel(
        cooperative_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        purpose="savings",
        amount_kobo=10_000,
        reference="fake-1",
    )
    assert channel.checkout_url is not None
    transaction = await fake.fetch_transaction("fake-1")
    assert transaction.net_kobo == 9_900
