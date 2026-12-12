"""NavCountService with fake repositories: it only combines the three counts, passing the
right filters through (SH-01, SH-02)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.core import clock
from app.core.approval_constants import ApprovalTab
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.repositories.approval import ApprovalRepository
from app.repositories.message import MessageThreadRepository
from app.repositories.records import TaskFilters, TaskRecordRepository
from app.services.nav_count_service import NavCountService
from app.services.subject_access import SubjectAccess, SubjectRepository

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class FakeApprovals:
    def __init__(self, total: int) -> None:
        self.total = total
        self.calls: list[dict[str, Any]] = []

    async def tab_counts(self, **kw: Any) -> dict[ApprovalTab, int]:
        self.calls.append(kw)
        return {
            ApprovalTab.ALL: self.total,
            ApprovalTab.DEADLINE_RISK: 0,
            ApprovalTab.MONEY: 0,
            ApprovalTab.DECISIONS: 0,
        }


class FakeThreads:
    def __init__(self, total: int) -> None:
        self.total = total
        self.calls: list[dict[str, Any]] = []

    async def count(self, **kw: Any) -> int:
        self.calls.append(kw)
        return self.total


class FakeTasks:
    def __init__(self, total: int) -> None:
        self.total = total
        self.calls: list[TaskFilters] = []

    async def count(self, filters: TaskFilters) -> int:
        self.calls.append(filters)
        return self.total


def build(
    actor: uuid.UUID | None, role: Role = Role.OWNER
) -> tuple[NavCountService, FakeApprovals, FakeThreads, FakeTasks, SubjectAccess]:
    approvals, threads, tasks = FakeApprovals(3), FakeThreads(2), FakeTasks(4)
    access = SubjectAccess(permissions_for(role), cast(SubjectRepository, object()))
    ctx = TenantContext(
        tenant_id=uuid.uuid4(),
        actor_type=ActorType.HUMAN if actor else ActorType.SYSTEM,
        actor_id=actor,
    )
    service = NavCountService(
        ctx,
        cast(ApprovalRepository, approvals),
        cast(MessageThreadRepository, threads),
        cast(TaskRecordRepository, tasks),
        access,
    )
    return service, approvals, threads, tasks, access


async def test_returns_the_three_repository_counts() -> None:
    service, *_ = build(uuid.uuid4())
    result = await service.counts()
    assert result.model_dump() == {"approvals": 3, "inbox": 2, "tasks": 4}


async def test_approvals_use_pending_status_and_the_clock() -> None:
    service, approvals, *_ = build(uuid.uuid4())
    with clock.frozen_at(NOW):
        await service.counts()
    assert approvals.calls == [{"status": "pending", "automation": None, "now": NOW}]


async def test_inbox_counts_unread_and_not_archived() -> None:
    service, _, threads, *_ = build(uuid.uuid4())
    await service.counts()
    assert threads.calls == [{"unread": True, "archived": False}]


@pytest.mark.parametrize("role", [Role.OWNER, Role.OPS, Role.FINANCE, Role.VIEWER])
async def test_tasks_are_mine_open_and_limited_to_readable_record_types(role: Role) -> None:
    me = uuid.uuid4()
    service, _, _, tasks, access = build(me, role)
    await service.counts()
    (filters,) = tasks.calls
    assert filters.assignee_id == me
    assert filters.open_only is True
    assert filters.include_archived is False
    assert filters.record_types == [t.value for t in access.readable()]
    assert filters.record_types  # every role reads something


async def test_without_a_person_no_tasks_are_counted_and_none_are_queried() -> None:
    service, _, _, tasks, _ = build(None)
    assert (await service.counts()).tasks == 0
    assert tasks.calls == []
