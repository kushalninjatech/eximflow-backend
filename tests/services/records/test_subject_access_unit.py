"""SubjectAccess with a scripted repository: the order of checks (403, then 404, then 409),
task access through the task's record, and label filtering."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

import pytest

from app.core.constants import Role
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import permissions_for
from app.core.subjects import SubjectType
from app.repositories.archive import Dependents
from app.repositories.subjects import SubjectRow
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import SubjectAccess, ensure_not_archived

LIVE = uuid.uuid4()
ARCHIVED = uuid.uuid4()
INVOICE = uuid.uuid4()
TASK = uuid.uuid4()


class Repo:
    def __init__(self) -> None:
        self.calls = 0
        self.rows = {
            (SubjectType.SHIPMENT, LIVE): SubjectRow(
                SubjectType.SHIPMENT, LIVE, "EXP-1", None, None
            ),
            (SubjectType.SHIPMENT, ARCHIVED): SubjectRow(
                SubjectType.SHIPMENT, ARCHIVED, "EXP-2", None, datetime(2026, 1, 1, tzinfo=UTC)
            ),
            (SubjectType.INVOICE, INVOICE): SubjectRow(
                SubjectType.INVOICE, INVOICE, "INV-1", None, None
            ),
            (SubjectType.TASK, TASK): SubjectRow(
                SubjectType.TASK, TASK, None, "Pay duty", None, ("invoice", INVOICE)
            ),
        }

    async def get(self, t: SubjectType, i: uuid.UUID) -> SubjectRow | None:
        self.calls += 1
        return self.rows.get((t, i))

    async def describe(
        self, pairs: Iterable[tuple[SubjectType, uuid.UUID]]
    ) -> dict[tuple[SubjectType, uuid.UUID], SubjectRow]:
        return {p: self.rows[p] for p in pairs if p in self.rows}


def access(role: Role) -> tuple[SubjectAccess, Repo]:
    repo = Repo()
    return SubjectAccess(permissions_for(role), repo), repo  # type: ignore[arg-type]


async def test_permission_is_checked_before_existence() -> None:
    a, repo = access(Role.OPS)
    with pytest.raises(PermissionDeniedError):
        await a.require(SubjectType.INVOICE, uuid.uuid4())
    assert repo.calls == 0


async def test_missing_then_archived() -> None:
    a, _ = access(Role.OPS)
    with pytest.raises(NotFoundError):
        await a.require(SubjectType.SHIPMENT, uuid.uuid4())
    subject = await a.require(SubjectType.SHIPMENT, ARCHIVED)
    assert subject.archived
    assert subject.label == "EXP-2"
    with pytest.raises(ConflictError):
        await a.require(SubjectType.SHIPMENT, ARCHIVED, write=True)
    viewer, _ = access(Role.VIEWER)
    with pytest.raises(PermissionDeniedError):
        await viewer.require(SubjectType.SHIPMENT, LIVE, write=True)


async def test_a_task_is_as_open_as_its_record() -> None:
    finance, _ = access(Role.FINANCE)
    assert (await finance.require(SubjectType.TASK, TASK)).label == "Pay duty"
    ops, _ = access(Role.OPS)
    with pytest.raises(PermissionDeniedError):
        await ops.require(SubjectType.TASK, TASK)


async def test_visible_drops_what_the_role_cannot_read() -> None:
    ops, _ = access(Role.OPS)
    seen = await ops.visible(
        [(SubjectType.SHIPMENT, LIVE), (SubjectType.INVOICE, INVOICE), (SubjectType.TASK, TASK)]
    )
    assert set(seen) == {(SubjectType.SHIPMENT, LIVE)}
    owner, _ = access(Role.OWNER)
    assert len(await owner.visible(list(Repo().rows))) == 4


def test_archive_helpers() -> None:
    ensure_can_see_archived(permissions_for(Role.VIEWER), False)
    with pytest.raises(PermissionDeniedError):
        ensure_can_see_archived(permissions_for(Role.OPS), True)
    ensure_can_see_archived(permissions_for(Role.ADMIN), True)
    ensure_no_dependents([])
    with pytest.raises(ConflictError) as err:
        ensure_no_dependents([Dependents(SubjectType.QUOTATION, 7, ["QT-1", "QT-2"])])
    assert err.value.details == {
        "code": "has_dependents",
        "dependents": [
            {
                "subject_type": "quotation",
                "label": "Quotation",
                "count": 7,
                "refs": ["QT-1", "QT-2"],
            }
        ],
    }


def test_jsonable() -> None:
    uid = uuid.uuid4()
    assert jsonable(uid) == str(uid)
    assert jsonable(datetime(2026, 1, 1, tzinfo=UTC)) == "2026-01-01T00:00:00+00:00"
    assert jsonable(SubjectType.TASK) == "task"
    assert jsonable([uid]) == [str(uid)]
    assert jsonable(3) == 3


def test_ensure_not_archived() -> None:
    ensure_not_archived(None)
    with pytest.raises(ConflictError) as err:
        ensure_not_archived(datetime(2026, 1, 1, tzinfo=UTC))
    assert err.value.details == {"code": "subject_archived"}
    assert err.value.http_status == 409
