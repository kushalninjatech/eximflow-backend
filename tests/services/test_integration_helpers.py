"""Small pure helpers of the webhook, Clerk, intake and import services; the worker task."""

from __future__ import annotations

import base64
import uuid
from typing import Any

import pytest

from app.core import tenancy
from app.core.integration_constants import ImportField
from app.core.tenancy import TenantContext
from app.schemas.imports import ColumnProposal
from app.services.clerk_sync_service import full_name, primary_email, slugify
from app.services.import_service import _safe_filename, summary_message
from app.services.intake_service import IngestError, IngestOutcome, _decode_file, _message_prefix
from app.services.webhook_service import INGEST_TASK, composio_account_id, composio_trigger_slug


@pytest.mark.parametrize(
    ("envelope", "account"),
    [
        ({"metadata": {"connected_account_id": "ca_v3"}}, "ca_v3"),
        ({"data": {"connection_id": "ca_v2"}}, "ca_v2"),
        ({"connection_id": "ca_v1"}, "ca_v1"),
        ({"metadata": {}}, None),
    ],
)
def test_composio_account_id_across_payload_versions(
    envelope: dict[str, Any], account: str | None
) -> None:
    assert composio_account_id(envelope) == account


def test_composio_trigger_slug() -> None:
    assert (
        composio_trigger_slug({"metadata": {"trigger_slug": "GMAIL_NEW_GMAIL_MESSAGE"}})
        == "GMAIL_NEW_GMAIL_MESSAGE"
    )
    assert composio_trigger_slug({"triggerName": "X"}) == "X"
    assert composio_trigger_slug({}) is None


@pytest.mark.parametrize(
    ("name", "fallback", "slug"),
    [
        ("Meridian Exports", "org_1", "meridian-exports"),
        ("!!", "org_ABC", "org-abc"),
        ("A", "", "workspace"),
    ],
)
def test_slugify(name: str, fallback: str, slug: str) -> None:
    assert slugify(name, fallback) == slug


def test_primary_email_and_name() -> None:
    user = {
        "primary_email_address_id": "b",
        "email_addresses": [
            {"id": "a", "email_address": "A@x.example"},
            {"id": "b", "email_address": "B@x.example"},
        ],
    }
    assert primary_email(user) == "b@x.example"
    assert (
        primary_email({"email_addresses": [{"id": "a", "email_address": "a@x.example"}]})
        == "a@x.example"
    )
    assert primary_email({}) is None
    assert full_name("Asha", None, "fallback") == "Asha"
    assert full_name(None, None, "fallback") == "fallback"


def test_decode_file_accepts_nested_base64() -> None:
    raw = b"%PDF synthetic"
    assert _decode_file({"data": {"content": base64.b64encode(raw).decode()}}) == raw
    assert _decode_file({"file": base64.urlsafe_b64encode(raw).decode().rstrip("=")}) == raw
    assert _decode_file({"data": "!!!"}) is None
    assert _decode_file({}) is None


def test_message_prefix_is_stable_and_opaque() -> None:
    a = _message_prefix("gmail", "<id@x>")
    assert a == _message_prefix("gmail", "<id@x>")
    assert a != _message_prefix("outlook", "<id@x>")
    assert "<" not in a


def test_safe_filename() -> None:
    assert _safe_filename("../../etc/passwd") == "passwd"
    assert _safe_filename("C:\\Users\\me\\Parties 2026 (final).xlsx") == "Parties_2026_final_.xlsx"
    assert _safe_filename("") == "upload"


def test_summary_message() -> None:
    def p(i: int, field: ImportField | None, ambiguous: bool = False) -> ColumnProposal:
        return ColumnProposal(
            column=i,
            header=f"H{i}",
            field=field,
            confidence=1,
            source="synonym",
            ambiguous=ambiguous,
        )

    assert summary_message([p(0, ImportField.EMAIL), p(1, None)]) == "Mapped 1 of 2 columns"
    assert summary_message([p(0, ImportField.EMAIL), p(1, None, True), p(2, None, True)]) == (
        "Mapped 1 of 3 columns; 2 columns are ambiguous"
    )


def test_ingest_task_is_registered() -> None:
    import app.workers.tasks  # noqa: F401
    from app.workers.celery_app import celery_app

    assert INGEST_TASK in celery_app.tasks


class _Service:
    def __init__(self, outcome: IngestOutcome | Exception) -> None:
        self.outcome = outcome
        self.seen: list[tuple[TenantContext, str, uuid.UUID]] = []

    async def ingest_event(
        self, ctx: TenantContext, *, event_key: str, connection_id: uuid.UUID
    ) -> IngestOutcome:
        self.seen.append((ctx, event_key, connection_id))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


async def test_ingest_task_body_reports_outcomes(tenant_a: TenantContext) -> None:
    from app.workers.ingest import ingest_message_body

    conn = uuid.uuid4()
    msg = uuid.uuid4()
    service = _Service(IngestOutcome(duplicate=False, message_id=msg, held=True))
    with tenancy.use(tenant_a):
        result = await ingest_message_body(service, event_key="k", connection_id=str(conn))  # type: ignore[arg-type]
        assert result == {"status": "stored", "message_id": str(msg), "held": True}
        dup = await ingest_message_body(
            _Service(IngestOutcome(duplicate=True)), event_key="k", connection_id=str(conn)
        )  # type: ignore[arg-type]
        assert dup["status"] == "duplicate"
        skipped = await ingest_message_body(
            _Service(IngestError("bad")), event_key="k", connection_id=str(conn)
        )  # type: ignore[arg-type]
        assert skipped == {"status": "skipped"}
    assert service.seen == [(tenant_a, "k", conn)]
