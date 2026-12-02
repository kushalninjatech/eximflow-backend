from __future__ import annotations

import logging
from pathlib import Path

import pytest

from bridge_support import TOKEN
from eximflow_tally_bridge.backoff import Backoff
from eximflow_tally_bridge.logging_setup import RedactingFilter, configure_logging, redact


@pytest.mark.parametrize(
    "text",
    [
        f"Authorization: Bearer {TOKEN}",
        f"key={TOKEN} trailing",
        "bearer abc.def.ghi",
    ],
)
def test_secrets_are_scrubbed(text: str) -> None:
    cleaned = redact(text)
    assert TOKEN not in cleaned
    assert "abc.def.ghi" not in cleaned
    assert "***" in cleaned


def make_record(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, msg, args, None)


def test_filter_rewrites_messages_and_arguments() -> None:
    record = make_record("calling with %s", f"Bearer {TOKEN}")
    assert RedactingFilter().filter(record)
    assert record.getMessage() == "calling with Bearer ***"
    plain = make_record("nothing secret here")
    RedactingFilter().filter(plain)
    assert plain.getMessage() == "nothing secret here"
    broken = make_record("bad %d format", "x")
    RedactingFilter().filter(broken)
    assert broken.getMessage() == "bad %d format"


def test_configured_handlers_write_a_scrubbed_file(tmp_path: Path) -> None:
    root = logging.getLogger()
    saved = list(root.handlers), root.level
    try:
        configure_logging(tmp_path / "logs", "INFO")
        logging.getLogger("eximflow_tally_bridge.test").info("token %s", TOKEN)
        for handler in root.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "bridge.log").read_text(encoding="utf-8")
        assert "token eftb_***" in text
        assert TOKEN not in text
        configure_logging(None, "DEBUG")
        assert logging.getLogger("httpx").level == logging.DEBUG
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        for handler in saved[0]:
            root.addHandler(handler)
        root.setLevel(saved[1])


def test_backoff_grows_and_caps() -> None:
    backoff = Backoff(base_s=2, cap_s=10, rand=lambda: 1.0)
    assert [backoff.next_delay() for _ in range(5)] == [2, 4, 8, 10, 10]
    backoff.reset()
    assert backoff.next_delay() == 2
    low = Backoff(base_s=2, cap_s=10, rand=lambda: 0.0)
    assert low.next_delay() == 1
