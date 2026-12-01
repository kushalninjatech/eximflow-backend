"""Notification rendering, recipient filtering, channel defaults and digest timing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.constants import Role
from app.core.permissions import Permission
from app.core.record_constants import NotificationKind
from app.models.notification import NotificationPreference
from app.repositories.records import Member
from app.services.notification_prefs import channels_for, default_channels
from app.services.notification_rules import RULES, Draft, _may_read, render
from app.services.notification_service import next_digest_at


def _member(role: Role) -> Member:
    return Member(uuid.uuid4(), role, "m@example.test", "Member", None)


def _draft(subject_type: str | None, requires: Permission | None = None) -> Draft:
    return Draft(NotificationKind.MENTION, [], subject_type, uuid.uuid4(), "k", requires=requires)


def test_render_fills_known_values_and_drops_missing_ones() -> None:
    title, body = render(
        NotificationKind.MENTION, {"actor": "Asha", "record": "EXP-0418", "excerpt": "VGM?"}
    )
    assert title == "Asha mentioned you"
    assert body == "EXP-0418: VGM?"
    title, body = render(NotificationKind.SHIPMENT_ALERT, {"record": "EXP-1"})
    assert title == "EXP-1:"
    assert body is None


def test_every_kind_renders() -> None:
    for kind in NotificationKind:
        title, _ = render(kind, {})
        assert isinstance(title, str)


@pytest.mark.parametrize(
    ("role", "subject", "allowed"),
    [
        (Role.OPS, "shipment", True),
        (Role.OPS, "invoice", False),
        (Role.FINANCE, "invoice", True),
        (Role.VIEWER, "task", True),
        (Role.VIEWER, "export", True),
    ],
)
def test_recipients_must_be_able_to_read_the_record(
    role: Role, subject: str, allowed: bool
) -> None:
    assert _may_read(_member(role), _draft(subject)) is allowed


def test_approval_notifications_need_the_decide_permission() -> None:
    draft = _draft("approval", Permission.APPROVALS_DECIDE)
    assert _may_read(_member(Role.OPS), draft)
    assert not _may_read(_member(Role.VIEWER), draft)


def test_channel_defaults_and_overrides() -> None:
    assert default_channels(NotificationKind.MENTION) == (True, True)
    assert default_channels(NotificationKind.CUTOFF_NEAR) == (True, False)
    assert channels_for(None, NotificationKind.TASK_ASSIGNED) == (True, True)
    pref = NotificationPreference(
        channels={"mention": {"in_app": False}, "cutoff_near": {"email": True}, "bad": 1}
    )
    assert channels_for(pref, NotificationKind.MENTION) == (False, True)
    assert channels_for(pref, NotificationKind.CUTOFF_NEAR) == (True, True)
    assert channels_for(pref, NotificationKind.EXPORT_READY) == (True, False)


def test_rules_cover_the_planned_events() -> None:
    for event in (
        "task.created",
        "shipment.task_added",
        "comment.created",
        "approval.created",
        "shipment.cutoff_reminder",
        "invoice.overdue",
        "tracking.alert",
        "shipment.status_changed",
        "export.completed",
        "task.reminder_due",
    ):
        assert event in RULES


@pytest.mark.parametrize(
    ("now", "hour", "zone", "expected"),
    [
        # 07:00 IST -> today 08:00 IST = 02:30 UTC
        (
            datetime(2026, 12, 1, 1, 30, tzinfo=UTC),
            8,
            "Asia/Kolkata",
            datetime(2026, 12, 1, 2, 30, tzinfo=UTC),
        ),
        # 09:00 IST -> tomorrow
        (
            datetime(2026, 12, 1, 3, 30, tzinfo=UTC),
            8,
            "Asia/Kolkata",
            datetime(2026, 12, 2, 2, 30, tzinfo=UTC),
        ),
        # exactly at the hour -> next day
        (
            datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
            8,
            "UTC",
            datetime(2026, 12, 2, 8, 0, tzinfo=UTC),
        ),
    ],
)
def test_next_digest_time(now: datetime, hour: int, zone: str, expected: datetime) -> None:
    assert next_digest_at(now, hour, ZoneInfo(zone)) == expected
