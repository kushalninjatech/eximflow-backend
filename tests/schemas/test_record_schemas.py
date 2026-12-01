"""Request validation of tasks, comments, files, interactions, exports and preferences."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.record_constants import COMMENT_MAX_CHARS, MAX_CHECKLIST_ITEMS, MAX_MENTIONS
from app.schemas.activity import AuditEntryRead, field_changes, field_label
from app.schemas.export import ExportCreate
from app.schemas.notification import NotificationPreferencesWrite, NotificationRead
from app.schemas.records import (
    ChecklistItemUpdate,
    CommentCreate,
    FileLinkCreate,
    InteractionCreate,
    InteractionRead,
    TaskCreate,
    TaskUpdate,
)

SID = str(uuid.uuid4())


def _task(**kw: Any) -> TaskCreate:
    return TaskCreate.model_validate(
        {"subject_type": "shipment", "subject_id": SID, "title": "VGM", **kw}
    )


def test_task_create_defaults() -> None:
    task = _task()
    assert task.priority.value == "normal"
    assert task.checklist == []


@pytest.mark.parametrize(
    "bad",
    [
        {"subject_type": "task"},
        {"subject_type": "not_a_record"},
        {"title": ""},
        {"title": "x" * 301},
        {"about_type": "booking"},
        {"about_id": SID},
        {"priority": "whenever"},
        {"due_at": "2026-12-01T10:00:00"},
        {"checklist": ["a"] * (MAX_CHECKLIST_ITEMS + 1)},
        {"surprise": 1},
    ],
)
def test_task_create_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _task(**bad)


@pytest.mark.parametrize("field", ["title", "status", "priority"])
def test_task_update_required_fields_cannot_be_cleared(field: str) -> None:
    with pytest.raises(ValidationError):
        TaskUpdate.model_validate({field: None})


def test_task_update_may_clear_optional_fields() -> None:
    update = TaskUpdate.model_validate({"assignee_user_id": None, "due_at": None})
    assert update.model_fields_set == {"assignee_user_id", "due_at"}


def test_checklist_update_rejects_null_label() -> None:
    with pytest.raises(ValidationError):
        ChecklistItemUpdate.model_validate({"label": None})


def test_comment_limits() -> None:
    ok = CommentCreate.model_validate({"subject_type": "party", "subject_id": SID, "body": " hi "})
    assert ok.body == "hi"
    for bad in (
        {"body": "   "},
        {"body": "x" * (COMMENT_MAX_CHARS + 1)},
        {"body": "x", "mentioned_user_ids": [str(uuid.uuid4())] * (MAX_MENTIONS + 1)},
    ):
        with pytest.raises(ValidationError):
            CommentCreate.model_validate({"subject_type": "party", "subject_id": SID, **bad})


def test_file_link_label_is_trimmed_and_bounded() -> None:
    body = {"document_id": SID, "subject_type": "invoice", "subject_id": SID}
    assert FileLinkCreate.model_validate({**body, "label": " Signed "}).label == "Signed"
    with pytest.raises(ValidationError):
        FileLinkCreate.model_validate({**body, "label": "x" * 121})


def test_interaction_validation_and_label() -> None:
    body = {
        "subject_type": "requirement",
        "subject_id": SID,
        "kind": "call",
        "occurred_at": "2026-12-01T10:00:00Z",
        "summary": "Discussed packing",
    }
    InteractionCreate.model_validate(body)
    with pytest.raises(ValidationError):
        InteractionCreate.model_validate({**body, "duration_minutes": 1441})
    with pytest.raises(ValidationError):
        InteractionCreate.model_validate({**body, "kind": "telepathy"})
    read = InteractionRead.model_validate(
        {
            **body,
            "id": SID,
            "direction": "outbound",
            "duration_minutes": None,
            "contact_id": None,
            "outcome": None,
            "next_step": None,
            "next_step_at": None,
            "created_at": datetime(2026, 12, 1, tzinfo=UTC),
            "created_by": None,
        }
    )
    assert read.kind_label == "Call"


def test_export_create_validation() -> None:
    e = ExportCreate.model_validate({"resource": "parties"})
    assert e.format.value == "csv"
    assert e.columns is None
    for bad in (
        {"resource": "secrets"},
        {"resource": "parties", "format": "pdf"},
        {"resource": "parties", "columns": []},
        {"resource": "parties", "columns": ["Bad Column"]},
        {"resource": "parties", "filters": {"unknown": 1}},
        {"resource": "parties", "filters": {"created_from": "2026-01-01T00:00:00"}},
    ):
        with pytest.raises(ValidationError):
            ExportCreate.model_validate(bad)


def test_preferences_write_bounds() -> None:
    NotificationPreferencesWrite.model_validate({"channels": {"mention": {"email": False}}})
    for bad in (
        {"digest_hour": 24},
        {"channels": {"spam": {}}},
        {"channels": {"mention": {"sms": True}}},
    ):
        with pytest.raises(ValidationError):
            NotificationPreferencesWrite.model_validate(bad)


def test_notification_read_has_a_label() -> None:
    n = NotificationRead.model_validate(
        {
            "id": SID,
            "kind": "mention",
            "subject_type": "shipment",
            "subject_id": SID,
            "title": "t",
            "body": None,
            "actor_id": None,
            "read_at": None,
            "created_at": datetime(2026, 12, 1, tzinfo=UTC),
        }
    )
    assert n.kind_label == "Mentions"


# ---------------------------------------------------------------- history diffs


def test_field_changes_normalise_every_shape() -> None:
    diffs = field_changes(
        {
            "status": {"from": "draft", "to": "sent"},
            "iban": {"changed": True},
            "contact.abc.city": {"from": None, "to": "Hamburg"},
            "legacy": 5,
        }
    )
    by_field = {d.field: d for d in diffs}
    assert by_field["status"].old == "draft"
    assert by_field["status"].new == "sent"
    assert by_field["iban"].masked
    assert by_field["iban"].new is None
    assert by_field["contact.abc.city"].label == "City"
    assert by_field["legacy"].new == 5
    assert [d.field for d in diffs] == sorted(by_field)


@pytest.mark.parametrize(
    ("field", "label"),
    [
        ("legal_name", "Legal name"),
        ("invoice.number", "Invoice number"),
        ("weird_thing", "Weird thing"),
    ],
)
def test_field_labels(field: str, label: str) -> None:
    assert field_label(field) == label


def test_audit_entry_carries_diffs() -> None:
    entry = AuditEntryRead.model_validate(
        {
            "id": SID,
            "created_at": datetime(2026, 12, 1, tzinfo=UTC),
            "actor_type": "human",
            "actor_id": None,
            "action": "update",
            "subject_type": "party",
            "subject_id": SID,
            "summary": None,
            "changes": {"name": {"from": "a", "to": "b"}},
            "ai_run_id": None,
        }
    )
    assert entry.diffs[0].old == "a"
    assert entry.diffs[0].new == "b"
