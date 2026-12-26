"""Paystack Charge API adapter with a mocked HTTP layer (no network)."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.domains.payments.paystack import PaystackProvider
from app.domains.payments.providers import (
    ProviderBadResponseError,
    ProviderDownError,
    ProviderRejectedError,
)

pytestmark = pytest.mark.unit

SECRET = "sk_test_unit3_adapter_secret"
REFERENCE = "ajo-0123456789abcdef0123456789abcdef"
EXPIRES = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)


def _provider(handler) -> PaystackProvider:
    return PaystackProvider(secret_key=SECRET, transport=httpx.MockTransport(handler))


async def _create(provider: PaystackProvider):
    return await provider.create_collection_channel(
        cooperative_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        purpose="savings",
        amount_kobo=500_000,
        reference=REFERENCE,
        channel="bank_transfer",
        email="member@example.test",
        subaccount_code="ACCT_test123",
        expires_at=EXPIRES,
    )


async def test_create_charge_success_sends_transfer_payload() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "status": True,
                "message": "Charge attempted",
                "data": {
                    "reference": REFERENCE,
                    "status": "pending_bank_transfer",
                    "account_name": "TEST-MANAGED-ACCOUNT",
                    "account_number": "1260257501",
                    "bank": {"name": "Test Bank"},
                    "account_expires_at": EXPIRES.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                },
            },
        )

    channel = await _create(_provider(handler))

    assert seen["url"] == "https://api.paystack.co/charge"
    assert seen["auth"] == f"Bearer {SECRET}"
    body = seen["body"]
    assert isinstance(body, dict)
    # Exact body: only fields Paystack accepts for a bank-transfer charge.
    assert set(body) == {"email", "amount", "reference", "subaccount", "bank_transfer"}
    assert body["email"] == "member@example.test"
    assert body["amount"] == 500000
    assert isinstance(body["amount"], int)
    assert body["reference"] == REFERENCE
    assert isinstance(body["subaccount"], str)
    assert body["subaccount"] == "ACCT_test123"
    assert body["bank_transfer"] == {
        "account_expires_at": EXPIRES.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    }
    assert SECRET not in json.dumps(body)
    assert channel.channel == "bank_transfer"
    assert channel.reference == REFERENCE
    assert channel.account_number == "1260257501"
    assert channel.account_name == "TEST-MANAGED-ACCOUNT"
    assert channel.bank_name == "Test Bank"
    assert channel.expires_at == EXPIRES


async def test_create_charge_4xx_is_rejected_without_secret(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": False, "message": "Invalid subaccount"})

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderRejectedError) as excinfo:
        await _create(_provider(handler))
    # Paystack's own message is surfaced safely in the error and the log.
    assert "Invalid subaccount" in str(excinfo.value)
    assert "Invalid subaccount" in caplog.text
    assert SECRET not in str(excinfo.value)
    assert SECRET not in caplog.text


async def test_create_charge_4xx_message_truncated_and_secret_redacted(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": False, "message": f"{SECRET} " + "x" * 500})

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderRejectedError) as excinfo:
        await _create(_provider(handler))
    assert SECRET not in str(excinfo.value)
    assert SECRET not in caplog.text
    assert len(str(excinfo.value)) <= 260


async def test_create_charge_5xx_is_provider_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"status": False, "message": "Bad gateway"})

    with pytest.raises(ProviderDownError):
        await _create(_provider(handler))


async def test_create_charge_timeout_is_provider_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(ProviderDownError):
        await _create(_provider(handler))


async def test_create_charge_malformed_body_is_bad_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    with pytest.raises(ProviderBadResponseError):
        await _create(_provider(handler))


async def test_create_charge_missing_account_details_is_bad_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": True, "data": {"reference": REFERENCE, "status": "pending"}},
        )

    with pytest.raises(ProviderBadResponseError):
        await _create(_provider(handler))


async def test_secret_never_appears_in_logs_or_errors(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=SECRET.encode())

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderDownError) as excinfo:
        await _create(_provider(handler))
    assert SECRET not in str(excinfo.value)
    assert SECRET not in caplog.text


async def test_create_charge_requires_email() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("network must not be called without an email")

    provider = _provider(handler)
    with pytest.raises(ProviderRejectedError):
        await provider.create_collection_channel(
            cooperative_id=uuid.uuid4(),
            member_id=uuid.uuid4(),
            purpose="savings",
            amount_kobo=1000,
            reference=REFERENCE,
            channel="bank_transfer",
            email=None,
            subaccount_code="ACCT_test123",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )


async def test_create_charge_sends_request_expiry_and_stores_provider_cap() -> None:
    request_expiry = (datetime.now(UTC) + timedelta(hours=24)).replace(microsecond=0)
    provider_expiry = request_expiry - timedelta(hours=16)
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "reference": REFERENCE,
                    "status": "pending_bank_transfer",
                    "account_name": "TEST-MANAGED-ACCOUNT",
                    "account_number": "1260257501",
                    "bank": {"name": "Test Bank"},
                    "account_expires_at": provider_expiry.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                },
            },
        )

    channel = await _provider(handler).create_collection_channel(
        cooperative_id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        purpose="savings",
        amount_kobo=500_000,
        reference=REFERENCE,
        channel="bank_transfer",
        email="member@example.test",
        subaccount_code="ACCT_test123",
        expires_at=request_expiry,
    )
    body = seen["body"]
    assert isinstance(body, dict)
    # Sent equal to the request expiry; Paystack caps it (docs: >8h defaults
    # to 8h) and the returned, earlier time is what we store.
    assert body["bank_transfer"] == {
        "account_expires_at": request_expiry.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    }
    assert channel.expires_at == provider_expiry
