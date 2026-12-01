"""No secrets or bodies in logs (hard rule 10, ASVS V7.1): structlog processors, the stdlib filter,
and a scan of every log call in app/."""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path

import pytest
import structlog

from app.core import logging as app_logging
from app.core.logging import (
    REDACTED,
    RedactingFilter,
    configure_logging,
    redact,
    redact_value,
    scrub_text,
)

APP = Path(__file__).resolve().parents[2] / "app"
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyXzEyMyJ9.c2lnbmF0dXJlLXZhbHVl"  # gitleaks:allow (synthetic, not a real token)


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "db_password",
        "api_key",
        "X-Api-Key",
        "authorization",
        "refresh_token",
        "client_secret",
        "iban",
        "account_number",
        "signature",
        "postgres_dsn",
        "owner_email",
        "phone",
        "body",
        "text",
        "html",
        "swift",
        "bic",
        "quote",
        "value_text",
        "private_key",
    ],
)
def test_sensitive_keys_are_redacted(key: str) -> None:
    out = redact(None, "info", {"event": "x", key: "s3cr3t-value"})
    assert out[key] == REDACTED


@pytest.mark.parametrize("key", ["shipment_id", "tenant_id", "status", "count", "limit_key"])
def test_ordinary_keys_pass(key: str) -> None:
    assert redact(None, "info", {"event": "x", key: "v"})[key] == "v"


def test_nested_structures_are_redacted() -> None:
    out = redact(
        None,
        "info",
        {
            "event": "x",
            "payload": {"to": "a", "body": "hello", "meta": [{"iban": "x"}, {"ok": 1}]},
            "items": [{"password": "p"}],
        },
    )
    assert out["payload"]["body"] == REDACTED
    assert out["payload"]["meta"][0]["iban"] == REDACTED
    assert out["payload"]["meta"][1] == {"ok": 1}
    assert out["items"][0]["password"] == REDACTED


def test_deep_nesting_is_cut() -> None:
    value: object = "leaf"
    for _ in range(20):
        value = {"n": value}
    out = redact_value(value)
    text = json.dumps(out)
    assert REDACTED in text


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("auth failed for Bearer abc.def-123", "abc.def-123"),
        (f"token was {JWT} today", JWT),
        ("connect postgresql+asyncpg://eximflow_app:hunter2@db:5432/x", "hunter2"),
        ("redis://default:pa55@cache:6379/0 refused", "pa55"),
        (
            "GET https://b.s3.amazonaws.com/k?X-Amz-Credential=AKIA/x&X-Amz-Signature=deadbeef",
            "deadbeef",
        ),
        ("https://api.example/v1?api_key=sk_live_123&x=1", "sk_live_123"),
        ("pay to DE89 3704 0044 0532 0130 00 please", "3704 0044"),
        ("pay to GB29NWBK60161331926819", "GB29NWBK60161331926819"),
    ],
)
def test_secrets_inside_text_are_scrubbed(raw: str, secret: str) -> None:
    assert secret not in scrub_text(raw)


def test_event_message_is_scrubbed_too() -> None:
    out = redact(None, "info", {"event": f"saw {JWT}"})
    assert JWT not in out["event"]


def test_ordinary_text_is_untouched() -> None:
    text = "shipment EXP-0418 booked on MSCU1234565 to DEHAM"
    assert scrub_text(text) == text


def test_stdlib_filter_scrubs_formatted_messages() -> None:
    record = logging.LogRecord(
        "httpx", logging.INFO, __file__, 1, "HTTP Request: %s", ("GET https://x?token=abc",), None
    )
    assert RedactingFilter().filter(record) is True
    assert "abc" not in record.getMessage()


def test_configured_logging_redacts_across_modules(capsys: pytest.CaptureFixture[str]) -> None:
    """Loggers from several modules, configured the way the app runs them."""
    structlog.reset_defaults()
    configure_logging()
    try:
        for name in ("auth", "outbox", "webhooks", "documents", "errors"):
            app_logging.get_logger(name).warning(
                "probe",
                authorization=f"Bearer {JWT}",
                payload={"body": "Dear buyer, our account is DE89370400440532013000"},
                error=f"failed: postgresql://u:topsecret@h/db and {JWT}",
                owner_email="owner@example.test",
            )
        logging.getLogger("httpx").warning("GET https://x/y?access_token=zzz123")
        out = capsys.readouterr().out
    finally:
        structlog.reset_defaults()
        configure_logging()
    for secret in (JWT, "topsecret", "Dear buyer", "DE89370400440532013000", "owner@example.test"):
        assert secret not in out
    assert "zzz123" not in out
    assert out.count("probe") == 5


def test_app_error_context_is_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    structlog.reset_defaults()
    configure_logging()
    try:
        app_logging.get_logger("errors").warning(
            "app_error", error_message="nope", subject="user_1", contact_email="a@b.example"
        )
        out = capsys.readouterr().out
    finally:
        structlog.reset_defaults()
        configure_logging()
    assert "a@b.example" not in out
    assert "user_1" in out


# ---------------------------------------------------------------- every log call in app/

_LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical"}
_LOGGER_NAMES = {"log", "logger", "_log", "LOG"}
# Words that suggest content or credentials. A log keyword containing one must be redacted by
# key, or be listed here as reviewed (it carries an id or a count, not the content).
_RISKY = (
    "body",
    "text",
    "content",
    "html",
    "password",
    "token",
    "secret",
    "iban",
    "account",
    "email",
    "phone",
    "address",
    "signature",
    "cookie",
    "quote",
    "credential",
)
# Keys whose name matches a risky word but whose value is reviewed to be an identifier only.
_REVIEWED_SAFE = frozenset[str](
    {
        "quote_id",  # a freight quote's UUID (services/freight/selection.py), not quoted text
    }
)


def _log_keywords() -> list[tuple[str, int, str]]:
    found = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _LOG_METHODS
            ):
                continue
            owner = node.func.value
            name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            if name not in _LOGGER_NAMES:
                continue
            found.extend(
                (str(path.relative_to(APP)), node.lineno, kw.arg) for kw in node.keywords if kw.arg
            )
    return found


def test_log_calls_are_found() -> None:
    assert len(_log_keywords()) > 50


def test_no_log_call_passes_unredacted_content() -> None:
    offenders = []
    for file, line, key in _log_keywords():
        lowered = key.lower()
        risky = any(word in lowered for word in _RISKY) and key not in _REVIEWED_SAFE
        if risky and redact(None, "info", {"event": "x", key: "v"})[key] != REDACTED:
            offenders.append(f"{file}:{line} {key}")
    assert offenders == []
