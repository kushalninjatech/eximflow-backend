"""Cost-bearing documents in the record framework (ADR 0089 amendment 1): roles that may not see
costs don't get them from `visible()` (search, lookup, labels) and are refused on `require()`;
tasks on such a document are hidden too; cost roles see everything."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import cast

import pytest

from app.core.constants import Role
from app.core.exceptions import PermissionDeniedError
from app.core.permissions import permissions_for
from app.core.subjects import SubjectType
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.subjects import SubjectRepository, SubjectRow
from app.services.cost_visibility import ensure_document_visible
from app.services.subject_access import SubjectAccess

COSTLY, PLAIN, TASK_ON_COSTLY, TASK_ON_PLAIN = (uuid.uuid4() for _ in range(4))


class FakeSubjects:
    def __init__(self) -> None:
        self.rows = {
            (SubjectType.DOCUMENT, COSTLY): SubjectRow(
                SubjectType.DOCUMENT, COSTLY, "PO-1", None, None
            ),
            (SubjectType.DOCUMENT, PLAIN): SubjectRow(
                SubjectType.DOCUMENT, PLAIN, "QT-1", None, None
            ),
            (SubjectType.TASK, TASK_ON_COSTLY): SubjectRow(
                SubjectType.TASK, TASK_ON_COSTLY, None, "Check", None, ("document", COSTLY)
            ),
            (SubjectType.TASK, TASK_ON_PLAIN): SubjectRow(
                SubjectType.TASK, TASK_ON_PLAIN, None, "Check", None, ("document", PLAIN)
            ),
        }

    async def cost_bearing_documents(self, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        return {i for i in ids if i == COSTLY}

    async def describe(
        self, pairs: Iterable[tuple[SubjectType, uuid.UUID]]
    ) -> dict[tuple[SubjectType, uuid.UUID], SubjectRow]:
        return {p: self.rows[p] for p in pairs if p in self.rows}

    async def get(self, subject_type: SubjectType, subject_id: uuid.UUID) -> SubjectRow | None:
        return self.rows.get((subject_type, subject_id))


def access(role: Role) -> SubjectAccess:
    return SubjectAccess(permissions_for(role), cast(SubjectRepository, FakeSubjects()))


ALL = [
    (SubjectType.DOCUMENT, COSTLY),
    (SubjectType.DOCUMENT, PLAIN),
    (SubjectType.TASK, TASK_ON_COSTLY),
    (SubjectType.TASK, TASK_ON_PLAIN),
]


async def test_viewers_see_only_documents_without_costs() -> None:
    seen = await access(Role.VIEWER).visible(ALL)
    assert set(seen) == {(SubjectType.DOCUMENT, PLAIN), (SubjectType.TASK, TASK_ON_PLAIN)}
    with pytest.raises(PermissionDeniedError):
        await access(Role.VIEWER).require(SubjectType.DOCUMENT, COSTLY)
    with pytest.raises(PermissionDeniedError):
        await access(Role.VIEWER).require(SubjectType.TASK, TASK_ON_COSTLY)
    assert (await access(Role.VIEWER).require(SubjectType.DOCUMENT, PLAIN)).id == PLAIN


@pytest.mark.parametrize("role", [Role.FINANCE, Role.SALES, Role.OWNER])
async def test_cost_roles_see_everything(role: Role) -> None:
    assert set(await access(role).visible(ALL)) == set(ALL)
    assert (await access(role).require(SubjectType.DOCUMENT, COSTLY)).id == COSTLY


class FakeCostRepo:
    async def is_cost_bearing(self, document_id: uuid.UUID) -> bool:
        return document_id == COSTLY


async def test_ensure_document_visible() -> None:
    repo = cast(CostDocumentRepository, FakeCostRepo())
    await ensure_document_visible(repo, COSTLY, costs_visible=True)
    await ensure_document_visible(repo, PLAIN, costs_visible=False)
    with pytest.raises(PermissionDeniedError) as exc:
        await ensure_document_visible(repo, COSTLY, costs_visible=False)
    assert exc.value.details == {"code": "costs_hidden"}
