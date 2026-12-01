"""Delivery state of a sent message (from its outbox item) and thread state (ADRs 0096, 0097)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.message_constants import OutboundStatus
from app.models.message import MessageThread
from app.models.messaging import OutboundMessage
from app.repositories.messaging import SentRow
from app.services.inbox_actions_service import is_archived, is_unread
from app.services.inbox_service import thread_summary
from app.services.message_service import outbound_status

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def row(status: str, send_at: datetime | None = None) -> SentRow:
    message = OutboundMessage(send_at=send_at)
    return SentRow(message, status, None, None, None)


@pytest.mark.parametrize(
    ("status", "send_at", "expected"),
    [
        ("sent", None, OutboundStatus.SENT),
        ("failed", None, OutboundStatus.FAILED),
        ("cancelled", None, OutboundStatus.CANCELLED),
        ("dispatching", None, OutboundStatus.SENDING),
        ("pending", None, OutboundStatus.QUEUED),
        ("pending", NOW + timedelta(hours=1), OutboundStatus.SCHEDULED),
        ("pending", NOW - timedelta(hours=1), OutboundStatus.QUEUED),
    ],
)
def test_outbound_status(status: str, send_at: datetime | None, expected: OutboundStatus) -> None:
    assert outbound_status(row(status, send_at), NOW) is expected


def thread(**kw: object) -> MessageThread:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "channel": "email",
        "provider": "gmail",
        "subject": None,
        "participants": [],
        "party_id": None,
        "shipment_id": None,
        "order_id": None,
        "link_status": "needs_linking",
        "summary": None,
        "risk_flags": [],
        "held": False,
        "hold_reason": None,
        "message_count": 1,
        "last_message_at": NOW,
        "last_message_preview": None,
        "updated_at": NOW,
        "version": 1,
        "read_at": None,
        "archived_at": None,
    }
    values.update(kw)
    return MessageThread(**values)


def test_unread_until_read_after_the_last_message() -> None:
    assert is_unread(thread())
    assert not is_unread(thread(read_at=NOW))
    assert is_unread(thread(read_at=NOW - timedelta(minutes=1)))
    assert not is_unread(thread(last_message_at=None))


def test_archived_until_a_newer_message_arrives() -> None:
    assert not is_archived(thread())
    assert is_archived(thread(archived_at=NOW))
    assert not is_archived(thread(archived_at=NOW - timedelta(minutes=1)))
    assert is_archived(thread(archived_at=NOW, last_message_at=None))


def test_summary_carries_the_computed_state() -> None:
    summary = thread_summary(thread(archived_at=NOW, read_at=NOW))
    assert summary.archived is True
    assert summary.unread is False
