"""Secret redaction for stdlib log records (httpx/httpcore request logs)."""

from __future__ import annotations

import io
import logging

from app.core.logging import configure_logging

# Obviously fake values, assembled so no secret-shaped literal sits in source.
FAKE_BOT_TOKEN = "123456" + ":" + "FAKE-BOT-TOKEN-FOR-TESTS"
FAKE_BEARER = "FAKE" + "-BEARER-TOKEN-FOR-TESTS"
FAKE_PROVIDER_KEY = "sk_" + "test_" + "FAKEKEYFORTESTS123456"


def _capture_root_log() -> tuple[io.StringIO, logging.StreamHandler]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logging.getLogger().addHandler(handler)
    # Re-running setup must attach the redaction filter to root handlers,
    # including one added after the first configure_logging call.
    configure_logging("INFO")
    return stream, handler


def test_httpx_and_httpcore_loggers_are_warning_after_setup() -> None:
    configure_logging("INFO")
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_telegram_url_bearer_and_provider_key_are_redacted() -> None:
    stream, handler = _capture_root_log()
    try:
        try:
            raise RuntimeError(f"provider rejected key {FAKE_PROVIDER_KEY}")
        except RuntimeError:
            logging.getLogger("httpx").warning(
                "HTTP Request: POST https://api.telegram.org/bot%s/sendMessage "
                "Authorization: Bearer %s",
                FAKE_BOT_TOKEN,
                FAKE_BEARER,
                exc_info=True,
            )
    finally:
        logging.getLogger().removeHandler(handler)
    output = stream.getvalue()
    assert FAKE_BOT_TOKEN not in output
    assert FAKE_BEARER not in output
    assert FAKE_PROVIDER_KEY not in output
    assert "[redacted]" in output
    assert "api.telegram.org" in output
    assert "sendMessage" in output


def test_normal_log_message_is_unchanged() -> None:
    stream, handler = _capture_root_log()
    try:
        logging.getLogger("ajo.worker").warning("delivered 3 notifications in 1.2s")
    finally:
        logging.getLogger().removeHandler(handler)
    assert stream.getvalue() == "WARNING ajo.worker delivered 3 notifications in 1.2s\n"
