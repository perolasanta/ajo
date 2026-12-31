"""Structured logging that redacts secrets and personal data."""

import logging
import re
import traceback

import structlog
from structlog.typing import EventDict, WrappedLogger

_REDACT = {
    "password",
    "pin",
    "otp",
    "token",
    "secret",
    "authorization",
    "cookie",
    "account_number",
    "bvn",
    "nin",
    "salary",
    "database_url",
}

# Secret shapes that can appear inside an otherwise ordinary log line, most
# often a request URL or header printed by an HTTP client library: a Telegram
# bot token in the path, a Bearer credential, a provider secret key.
_SECRET_PATTERNS = (
    (re.compile(r"bot\d+:[A-Za-z0-9_-]+"), "bot[redacted]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"\bsk_(?:test|live)_[A-Za-z0-9]+"), "sk_[redacted]"),
)


def redact_secrets(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class ConsentTokenPathFilter(logging.Filter):
    _token_path = re.compile(r"(/api/v1/confirm/[^/\s?]+/)[^/\s?]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access":
            message = record.getMessage()
            redacted = self._token_path.sub(r"\1[redacted]", message)
            if redacted != message:
                record.msg = redacted
                record.args = ()
        return True


class SecretRedactionFilter(logging.Filter):
    """Redact secret shapes from a record's message and exception text."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact_secrets(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        if record.exc_info and record.exc_info[0] is not None:
            exception_text = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = redact_secrets(exception_text).rstrip("\n")
        elif record.exc_text:
            record.exc_text = redact_secrets(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_secrets(record.stack_info)
        return True


def _redact(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    for key in list(event_dict):
        if any(part in key.lower() for part in _REDACT):
            event_dict[key] = "[redacted]"
        elif isinstance(event_dict[key], str):
            event_dict[key] = redact_secrets(event_dict[key])
    return event_dict


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=level, format="%(message)s")
    # HTTP client libraries log every request URL at INFO, and some of our
    # URLs carry credentials in the path (Telegram) or headers (Paystack).
    for logger_name in ("httpx", "httpcore"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(log_filter, SecretRedactionFilter) for log_filter in handler.filters):
            handler.addFilter(SecretRedactionFilter())
    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(log_filter, ConsentTokenPathFilter) for log_filter in access_logger.filters
    ):
        access_logger.addFilter(ConsentTokenPathFilter())
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
    )
