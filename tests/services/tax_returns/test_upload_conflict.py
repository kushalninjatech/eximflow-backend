"""Two first uploads of the same return and period race (#864 review): the loser's unique-key
violation becomes 409 `upload_conflict`, not a 500. Hermetic: fake session and repositories."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import ActorType
from app.core.exceptions import ConflictError
from app.core.tenancy import TenantContext
from app.models.tax_return import TaxReturnLine, TaxReturnUpload
from app.repositories.tax_return import TaxReturnRepository, TaxReturnUploadConflictError
from app.services.tax_returns.service import TaxReturnService
from tests.packs.gstr1_samples import dump, example

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _violation(key: str) -> IntegrityError:
    return IntegrityError(
        "INSERT INTO tax_return_uploads ...",
        {},
        Exception(f'duplicate key value violates unique constraint "{key}"'),
    )


class FakeSession:
    """Fails the flush that inserts the upload; records whether the savepoint was left by an
    error."""

    def __init__(self, error: IntegrityError) -> None:
        self.error = error
        self.added: list[object] = []
        self.rolled_back = False

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        try:
            yield
        except BaseException:
            self.rolled_back = True
            raise

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def add_all(self, objs: Sequence[object]) -> None:
        self.added.extend(objs)

    async def flush(self) -> None:
        if any(isinstance(o, TaxReturnUpload) for o in self.added):
            raise self.error


def _upload() -> TaxReturnUpload:
    return TaxReturnUpload(kind_code="IN_GSTR1", tax_id="X", period="2026-11", version=1)


@pytest.mark.parametrize("key", ["uq_tax_return_uploads_current", "uq_tax_return_uploads_version"])
async def test_store_turns_the_race_into_a_conflict(key: str) -> None:
    session = FakeSession(_violation(key))
    repo = TaxReturnRepository(cast(AsyncSession, session))
    previous = _upload()
    with pytest.raises(TaxReturnUploadConflictError):
        await repo.store(
            _upload(), [TaxReturnLine(line_no=1)], superseding=previous, superseded_at=NOW
        )
    assert session.rolled_back


async def test_store_reraises_other_integrity_errors() -> None:
    session = FakeSession(_violation("fk_tax_return_uploads_entity_id_legal_entities"))
    repo = TaxReturnRepository(cast(AsyncSession, session))
    with pytest.raises(IntegrityError):
        await repo.store(_upload(), [], superseding=None, superseded_at=NOW)


class FakeUploads:
    def __init__(self) -> None:
        self.entity_id = uuid.uuid4()
        self.stored = 0

    async def entities_with_tax_id(self, type_code: str, number: str) -> list[uuid.UUID]:
        return [self.entity_id]

    def in_scope(self, entity_id: uuid.UUID) -> bool:
        return True

    async def current(self, **kw: Any) -> TaxReturnUpload | None:
        return None

    async def last_version(self, **kw: Any) -> int:
        return 0

    async def store(self, *args: Any, **kw: Any) -> None:
        self.stored += 1
        raise TaxReturnUploadConflictError


class FakeEntities:
    async def all_live(self) -> list[Any]:
        return [SimpleNamespace(country="IN")]

    async def get_live(self, entity_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="IN")


class Unused:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"{name} must not be called on a conflict")


async def test_upload_race_is_409_upload_conflict() -> None:
    uploads = FakeUploads()
    service = TaxReturnService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM),
        cast(Any, uploads),
        cast(Any, Unused()),
        cast(Any, FakeEntities()),
        cast(Any, Unused()),
        cast(Any, Unused()),  # no audit
        cast(Any, Unused()),  # no event
    )
    with pytest.raises(ConflictError) as err:
        await service.upload("IN_GSTR1", "GSTR1.json", dump(example()))
    assert err.value.http_status == 409
    assert err.value.details == {"code": "upload_conflict"}
    assert uploads.stored == 1
