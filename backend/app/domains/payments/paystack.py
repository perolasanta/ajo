"""Paystack adapter, pure parts only (unit 1): signature verify + parsing.

No HTTP calls and no secrets in code; the secret key is passed in by the
caller. HTTP collection/settlement calls land in later delivery units.
"""

from __future__ import annotations

from app.domains.payments.providers import ProviderEvent, UnsupportedProviderEvent


class PaystackProvider:
    provider_code = "paystack"

    def __init__(self, *, secret_key: str) -> None:
        self._secret_key = secret_key

    def verify_and_parse_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> ProviderEvent | UnsupportedProviderEvent:
        raise NotImplementedError
