"""Structured logging setup (structlog) — JSON in prod, console in dev.

Every line carries `cell_id` and, inside a tenant context, `tenant_id`. Sensitive keys are redacted:
message and document bodies never reach logs.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

from app.core import tenancy
from app.core.config import get_settings

REDACTED = "[redacted]"
# Matched as substrings of lower-cased keys.
SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "cookie",
    "account_number",
    "iban",
    "private_key",
    "credential",
    "signature",
    "dsn",
    "email",
    "phone",
)
# Matched exactly.
SENSITIVE_KEYS = frozenset(
    {"body", "text", "content", "html", "message_body", "swift", "bic", "quote", "value_text"}
)
# Secrets that can hide inside free text (exception messages, URLs) whatever the key.
_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer tokens and JWTs
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer " + REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), REDACTED),
    # Passwords in connection strings: scheme://user:password@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^:/@\s]+):[^@\s]+@"), r"\1:" + REDACTED + "@"),
    # Signed URL query parameters (S3 presigned, provider tokens)
    (
        re.compile(
            r"(?i)([?&](?:x-amz-signature|x-amz-credential|x-amz-security-token|signature|"
            r"token|access_token|api_key|apikey|key)=)[^&\s\"']+"
        ),
        r"\1" + REDACTED,
    ),
    # IBANs (two letters, two check digits, 11-30 alphanumerics)
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b"), REDACTED),
)
_MAX_DEPTH = 6


def scrub_text(value: str) -> str:
    for pattern, replacement in _VALUE_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().replace("-", "_")
    return lowered in SENSITIVE_KEYS or any(part in lowered for part in SENSITIVE_KEY_PARTS)


def redact_value(value: Any, depth: int = 0) -> Any:
    """Redact sensitive keys inside nested dicts/lists and secrets inside strings."""
    if depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {
            k: REDACTED
            if isinstance(k, str) and _is_sensitive_key(k)
            else redact_value(v, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact_value(v, depth + 1) for v in value]
    return value


def redact(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in list(event_dict):
        if key == "event":
            if isinstance(event_dict[key], str):
                event_dict[key] = scrub_text(event_dict[key])
            continue
        if _is_sensitive_key(key):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = redact_value(event_dict[key])
    return event_dict


class RedactingFilter(logging.Filter):
    """The same scrubbing for stdlib loggers (uvicorn, httpx, SQLAlchemy, Celery), whose messages
    never pass through structlog's processors."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            return True
        scrubbed = scrub_text(message)
        if scrubbed != message:
            record.msg, record.args = scrubbed, None
        return True


def _add_cell_and_tenant(
    _: Any, __: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    event_dict.setdefault("cell_id", get_settings().cell_id)
    ctx = tenancy.current_or_none()
    if ctx is not None:
        event_dict.setdefault("tenant_id", str(ctx.tenant_id))
    return event_dict


def configure_logging() -> None:
    settings = get_settings()
    level = logging.getLevelNamesMapping().get(settings.log_level.upper(), logging.INFO)

    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
    if settings.is_prod:
        # Request URLs of every outbound call: noise, and a place secrets hide.
        logging.getLogger("httpx").setLevel(logging.WARNING)

    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_cell_and_tenant,
        redact,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    processors.append(
        structlog.processors.JSONRenderer() if settings.is_prod else structlog.dev.ConsoleRenderer()
    )

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
