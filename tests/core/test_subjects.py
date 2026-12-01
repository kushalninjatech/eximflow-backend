"""The subject registry: every kind has a spec, and readable kinds follow the role."""

from __future__ import annotations

import pytest

from app.core import copy
from app.core.constants import Role
from app.core.permissions import Permission, permissions_for
from app.core.subjects import SUBJECTS, TASK_SUBJECTS, SubjectType, readable_types, spec_for


def test_every_subject_type_has_a_spec_and_a_label() -> None:
    assert set(SUBJECTS) == set(SubjectType)
    for t in SubjectType:
        assert spec_for(t).type is t
        assert t.value in copy.SUBJECT_LABELS


def test_tasks_cannot_be_on_tasks_and_inherit_access() -> None:
    assert SubjectType.TASK not in TASK_SUBJECTS
    assert spec_for(SubjectType.TASK).inherits_access


@pytest.mark.parametrize(
    ("role", "visible", "hidden"),
    [
        (Role.OWNER, {SubjectType.INVOICE, SubjectType.SHIPMENT, SubjectType.PARTY}, set()),
        (Role.OPS, {SubjectType.SHIPMENT, SubjectType.PARTY}, {SubjectType.INVOICE}),
        (Role.FINANCE, {SubjectType.INVOICE, SubjectType.PAYMENT}, set()),
        (Role.VIEWER, {SubjectType.SHIPMENT}, {SubjectType.INVOICE, SubjectType.PAYMENT}),
    ],
)
def test_readable_types_follow_the_role(
    role: Role, visible: set[SubjectType], hidden: set[SubjectType]
) -> None:
    readable = set(readable_types(permissions_for(role)))
    assert visible <= readable
    assert not hidden & readable
    assert SubjectType.TASK not in readable


def test_finance_documents_need_finance_permissions() -> None:
    assert spec_for(SubjectType.INVOICE).read is Permission.FINANCE_READ
    assert spec_for(SubjectType.INVOICE).write is Permission.FINANCE_WRITE
    assert spec_for(SubjectType.DOCUMENT).write is Permission.DOCUMENTS_WRITE


def test_owners_and_admins_see_archived_records_others_do_not() -> None:
    for role in (Role.OWNER, Role.ADMIN):
        assert Permission.RECORDS_ARCHIVED in permissions_for(role)
    for role in (Role.OPS, Role.FINANCE, Role.VIEWER):
        assert Permission.RECORDS_ARCHIVED not in permissions_for(role)


def test_record_framework_copy_never_says_agent() -> None:
    texts: list[str] = []
    for table in (
        copy.RECORDS,
        copy.SUBJECT_LABELS,
        copy.ARCHIVE,
        copy.TASKS,
        copy.COMMENTS,
        copy.FILES,
        copy.INTERACTIONS,
        copy.NOTIFICATIONS,
        copy.NOTIFICATION_KIND_LABELS,
        copy.EXPORTS,
        copy.EXPORT_COLUMNS,
        copy.SEARCH,
        copy.MATCHED_ON_LABELS,
        copy.HISTORY_FIELD_LABELS,
        copy.RECORD_EVENT_LINES,
    ):
        texts += list(table.values())
    for kind in copy.NOTIFICATION_TEXT.values():
        texts += list(kind.values())
    assert texts
    assert not [t for t in texts if "agent" in t.lower()]
