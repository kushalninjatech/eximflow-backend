"""Config, ids, clock, tenancy, logging redaction and display copy."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.ids import new_id
from app.core.logging import REDACTED, redact
from app.core.tenancy import TenantContext


def test_settings_read_flat_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CELL_ID", "aps1-1")
    monkeypatch.setenv("S3_BUCKET", "eximflow-aps1-1")
    monkeypatch.setenv("APP_ENV", "production")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.cell_id == "aps1-1"
    assert s.s3_bucket == "eximflow-aps1-1"
    assert s.app_env is AppEnv.PRODUCTION
    assert s.is_prod
    assert not s.allows_fakes


def test_ids_are_uuid7_and_time_ordered() -> None:
    ids = [new_id() for _ in range(1000)]
    assert all(i.version == 7 for i in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == 1000


def test_clock_freezes_and_advances() -> None:
    at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    with clock.frozen_at(at):
        assert clock.now() == at
        clock.advance(timedelta(hours=48))
        assert clock.now() == at + timedelta(hours=48)
    assert clock.now() != at


def test_clock_refuses_naive_times() -> None:
    naive = datetime(2026, 1, 1)  # noqa: DTZ001 - the point of the test
    with pytest.raises(ValueError, match="timezone-aware"), clock.frozen_at(naive):
        pass


def test_tenant_context_is_immutable() -> None:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type="system")
    with pytest.raises(ValidationError):
        ctx.tenant_id = uuid.uuid4()  # type: ignore[misc]


def test_log_redaction() -> None:
    event = {
        "event": "inbound_message",
        "body": "Dear sir, our new account is…",
        "authorization": "Bearer x",
        "db_password": "p",
        "content_type": "application/pdf",
    }
    out = redact(None, "info", event)
    assert out["body"] == REDACTED
    assert out["authorization"] == REDACTED
    assert out["db_password"] == REDACTED
    assert out["content_type"] == "application/pdf"
    assert out["event"] == "inbound_message"


def test_copy_never_says_agent() -> None:
    offenders = [s for s in copy.all_strings() if re.search(r"\bagents?\b", s, re.IGNORECASE)]
    assert offenders == []
