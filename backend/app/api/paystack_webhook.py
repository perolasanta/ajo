"""Public Paystack webhook endpoint (delivery unit 2).

No logged-in user: authenticity comes from the HMAC-SHA512 signature over the
raw body, verified before any payload field is trusted. There is no generic
HTTP rate-limit pattern in this repo to reuse; protection here is the
signature check plus a strict body-size limit.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.errors import Conflict, PayloadTooLarge
from app.domains.payments.providers import WebhookSignatureError
from app.domains.payments.webhooks import process_paystack_webhook

webhook_router = APIRouter(tags=["paystack-webhook"])

MAX_WEBHOOK_BODY_BYTES = 256 * 1024


@webhook_router.post("/webhooks/paystack")
async def paystack_webhook(request: Request) -> JSONResponse:
    secret = get_settings().paystack_secret_key.get_secret_value()
    if not secret:
        return JSONResponse(status_code=503, content={"ok": False})
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_WEBHOOK_BODY_BYTES:
                raise PayloadTooLarge("Webhook body is too large")
        except ValueError:
            return JSONResponse(status_code=400, content={"ok": False})
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_WEBHOOK_BODY_BYTES:
            raise PayloadTooLarge("Webhook body is too large")
    try:
        await process_paystack_webhook(
            raw_body=bytes(body),
            signature=request.headers.get("x-paystack-signature"),
            secret_key=secret,
            ip=request.client.host if request.client else None,
        )
    except WebhookSignatureError:
        return JSONResponse(status_code=401, content={"ok": False})
    except Conflict:
        return JSONResponse(status_code=409, content={"ok": False})
    except ValueError:
        return JSONResponse(status_code=400, content={"ok": False})
    return JSONResponse(status_code=200, content={"ok": True})
