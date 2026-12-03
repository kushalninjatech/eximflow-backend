"""Interaction edit, archive and follow-up rules with fake collaborators (no database): who may
change a log, the 7-day window, the order of the checks (who and when before the version), and
when the follow-up task is made or moved (ADR 0398)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core import clock
from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.permissions import Permission
from app.core.shipment_constants import TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.interaction import Interaction
from app.schemas.records import InteractionCreate, InteractionUpdate
from app.services.interaction_service import (
    EDIT_WINDOW,
    InteractionListQuery,
    InteractionService,
)

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
AUTHOR = uuid.uuid4()
OTHER = uuid.uuid4()
SUBJECT = uuid.uuid4()


class Env:
    def __init__(
        self, *, actor: uuid.UUID | None = AUTHOR, permissions: frozenset[Permission] | None = None
    ) -> None:
        self.ctx = TenantContext(
            tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=actor
        )
        self.access = MagicMock()
        self.access.require = AsyncMock()
        self.access.permissions = permissions or frozenset()
        self.access.readable.return_value = [SubjectType.PARTY]
        self.repo = MagicMock()
        for name in ("flush", "refresh", "add", "get", "get_locked"):
            setattr(self.repo, name, AsyncMock())
        self.repo.add.side_effect = self._persist
        self.repo.search = AsyncMock(return_value=([], None))
        self.contacts = MagicMock(get=AsyncMock())
        self.audit = MagicMock(record=AsyncMock())
        self.events = MagicMock(append=AsyncMock())
        self.tasks = MagicMock(create=AsyncMock(), get=AsyncMock(), update=AsyncMock())
        self.members = MagicMock(by_ids=AsyncMock(return_value={}))
        self.service = InteractionService(
            self.ctx,
            self.access,
            self.repo,
            self.contacts,
            self.audit,
            self.events,
            self.tasks,
            self.members,
        )

    @staticmethod
    def _persist(row: Interaction) -> Interaction:
        # What the database fills in on insert.
        row.id, row.created_at, row.version = uuid.uuid4(), NOW, 1
        return row

    def row(self, **kw: Any) -> Interaction:
        values: dict[str, Any] = {
            "id": uuid.uuid4(),
            "tenant_id": self.ctx.tenant_id,
            "subject_type": "party",
            "subject_id": SUBJECT,
            "kind": "call",
            "direction": "outbound",
            "occurred_at": NOW - timedelta(hours=1),
            "summary": "Agreed price",
            "created_by": AUTHOR,
            "created_at": NOW - timedelta(days=1),
            "version": 1,
            "next_step_at": NOW + timedelta(days=1),
            "task_id": None,
        }
        row = Interaction(**{**values, **kw})
        self.repo.get_locked.return_value = row
        self.repo.get.return_value = row
        return row


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


async def test_the_author_may_edit_up_to_the_last_second_of_the_window() -> None:
    env = Env()
    env.row(created_at=NOW - EDIT_WINDOW)
    read = await env.service.update(
        env.repo.get_locked.return_value.id,
        InteractionUpdate(summary="Agreed CIF"),
        expected_version=1,
    )
    assert read.summary == "Agreed CIF"
    assert read.version == 2


async def test_one_second_past_the_window_is_refused_with_its_code() -> None:
    env = Env()
    row = env.row(created_at=NOW - EDIT_WINDOW - timedelta(seconds=1))
    with pytest.raises(ConflictError) as err:
        await env.service.update(row.id, InteractionUpdate(summary="Late"), expected_version=1)
    assert err.value.details == {"code": "interaction_edit_window_closed"}
    assert row.summary == "Agreed price"


async def test_a_non_author_is_refused_before_the_window_and_the_version() -> None:
    env = Env(actor=OTHER)
    row = env.row(created_at=NOW - timedelta(days=30))
    with pytest.raises(PermissionDeniedError) as err:
        await env.service.update(row.id, InteractionUpdate(summary="x"), expected_version=99)
    assert err.value.details == {"code": "interaction_not_author"}


async def test_the_window_is_checked_before_the_version() -> None:
    env = Env()
    row = env.row(created_at=NOW - timedelta(days=8))
    with pytest.raises(ConflictError):
        await env.service.update(row.id, InteractionUpdate(summary="x"), expected_version=99)


async def test_a_stale_version_inside_the_window_is_a_precondition_failure() -> None:
    env = Env()
    row = env.row()
    with pytest.raises(PreconditionFailedError):
        await env.service.update(row.id, InteractionUpdate(summary="x"), expected_version=5)


async def test_an_archived_log_cannot_be_edited() -> None:
    env = Env()
    row = env.row(archived_at=NOW - timedelta(hours=1))
    with pytest.raises(ConflictError) as err:
        await env.service.update(row.id, InteractionUpdate(summary="x"), expected_version=1)
    assert err.value.details == {"code": "interaction_archived"}


async def test_an_edit_that_changes_nothing_writes_nothing() -> None:
    env = Env()
    row = env.row()
    read = await env.service.update(
        row.id, InteractionUpdate(summary="Agreed price"), expected_version=1
    )
    assert read.version == 1
    env.audit.record.assert_not_awaited()
    env.events.append.assert_not_awaited()


async def test_moving_next_step_at_moves_the_open_task() -> None:
    env = Env()
    task_id = uuid.uuid4()
    row = env.row(task_id=task_id)
    env.tasks.get.return_value = SimpleNamespace(
        id=task_id, version=4, status=TaskStatus.OPEN, archived_at=None
    )
    new_due = NOW + timedelta(days=3)
    await env.service.update(row.id, InteractionUpdate(next_step_at=new_due), expected_version=1)
    args, kwargs = env.tasks.update.await_args
    assert args[0] == task_id
    assert args[1].due_at == new_due
    assert kwargs == {"expected_version": 4}
    changes = env.audit.record.await_args.kwargs["changes"]
    assert set(changes) == {"next_step_at"}


@pytest.mark.parametrize("closed", [TaskStatus.DONE, TaskStatus.CANCELLED])
async def test_a_finished_task_is_left_alone(closed: TaskStatus) -> None:
    env = Env()
    task_id = uuid.uuid4()
    row = env.row(task_id=task_id)
    env.tasks.get.return_value = SimpleNamespace(
        id=task_id, version=4, status=closed, archived_at=None
    )
    await env.service.update(
        row.id, InteractionUpdate(next_step_at=NOW + timedelta(days=3)), expected_version=1
    )
    env.tasks.update.assert_not_awaited()


async def test_an_archived_task_is_left_alone() -> None:
    env = Env()
    task_id = uuid.uuid4()
    row = env.row(task_id=task_id)
    env.tasks.get.return_value = SimpleNamespace(
        id=task_id, version=4, status=TaskStatus.OPEN, archived_at=NOW
    )
    await env.service.update(
        row.id, InteractionUpdate(next_step_at=NOW + timedelta(days=3)), expected_version=1
    )
    env.tasks.update.assert_not_awaited()


async def test_clearing_next_step_at_keeps_the_task_as_it_is() -> None:
    env = Env()
    row = env.row(task_id=uuid.uuid4())
    read = await env.service.update(
        row.id, InteractionUpdate(next_step_at=None), expected_version=1
    )
    assert read.next_step_at is None
    env.tasks.update.assert_not_awaited()


async def test_a_member_without_admin_rights_cannot_archive_someone_elses_log() -> None:
    env = Env(actor=OTHER)
    row = env.row()
    with pytest.raises(PermissionDeniedError):
        await env.service.archive(row.id, expected_version=1)
    assert row.archived_at is None


async def test_settings_managers_archive_any_log_and_the_task_stays() -> None:
    env = Env(actor=OTHER, permissions=frozenset({Permission.SETTINGS_MANAGE}))
    row = env.row(task_id=uuid.uuid4(), created_at=NOW - timedelta(days=90))
    await env.service.archive(row.id, expected_version=1)
    assert row.archived_at == NOW
    assert row.version == 2
    env.tasks.update.assert_not_awaited()
    assert env.events.append.await_args.kwargs["type"] == "interaction.archived"


async def test_the_author_archives_their_own_log_after_the_window() -> None:
    env = Env()
    row = env.row(created_at=NOW - timedelta(days=90))
    await env.service.archive(row.id, expected_version=1)
    assert row.archived_at == NOW


async def test_archiving_twice_is_a_conflict() -> None:
    env = Env()
    row = env.row(archived_at=NOW)
    with pytest.raises(ConflictError):
        await env.service.archive(row.id, expected_version=1)


def _create(**kw: Any) -> InteractionCreate:
    return InteractionCreate.model_validate(
        {
            "subject_type": "party",
            "subject_id": str(SUBJECT),
            "kind": "call",
            "occurred_at": NOW.isoformat(),
            "summary": "Buyer wants 5% off",
            **kw,
        }
    )


async def test_a_task_without_a_date_is_refused_and_nothing_is_created() -> None:
    env = Env()
    with pytest.raises(UnprocessableError) as err:
        await env.service.log(_create(create_task=True, next_step="Send quote"))
    assert err.value.details == {"code": "next_step_at_required"}
    env.tasks.create.assert_not_awaited()
    env.repo.add.assert_not_awaited()


async def test_the_follow_up_task_is_built_from_the_next_step() -> None:
    env = Env()
    due = NOW + timedelta(days=1)
    env.tasks.create.return_value = SimpleNamespace(id=uuid.uuid4())
    read = await env.service.log(
        _create(create_task=True, next_step="Send revised quote", next_step_at=due.isoformat())
    )
    task = env.tasks.create.await_args.args[0]
    assert (task.title, task.due_at, task.assignee_user_id) == ("Send revised quote", due, AUTHOR)
    assert (task.subject_type, task.subject_id) == (SubjectType.PARTY, SUBJECT)
    assert read.task_id == env.tasks.create.return_value.id


async def test_without_a_next_step_the_task_title_names_the_kind() -> None:
    env = Env()
    env.tasks.create.return_value = SimpleNamespace(id=uuid.uuid4())
    await env.service.log(
        _create(kind="meeting", create_task=True, next_step_at=(NOW + timedelta(days=2)).isoformat())
    )
    assert env.tasks.create.await_args.args[0].title == "Follow up: Meeting"


async def test_no_task_is_made_unless_asked() -> None:
    env = Env()
    read = await env.service.log(_create(next_step_at=(NOW + timedelta(days=1)).isoformat()))
    env.tasks.create.assert_not_awaited()
    assert read.task_id is None


async def test_my_interactions_across_records_use_the_readable_types_and_whole_days() -> None:
    env = Env()
    await env.service.list(
        InteractionListQuery(
            created_by_me=True, occurred_from=date(2026, 12, 1), occurred_to=date(2026, 12, 7)
        ),
        cursor=None,
        limit=None,
    )
    filters = env.repo.search.await_args.args[0]
    assert filters.created_by == AUTHOR
    assert filters.subject_types == ["party"]
    assert filters.occurred_from == datetime(2026, 12, 1, tzinfo=UTC)
    assert filters.occurred_before == datetime(2026, 12, 8, tzinfo=UTC)


async def test_a_caller_with_no_user_has_no_interactions_of_their_own() -> None:
    env = Env(actor=None)
    page = await env.service.list(
        InteractionListQuery(created_by_me=True), cursor=None, limit=None
    )
    assert page.items == []
    env.repo.search.assert_not_awaited()
