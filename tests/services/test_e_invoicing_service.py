"""EInvoicingService with in-memory repositories: merging the pack's schemes with stored rows,
validation, versioning and the in-scope helper (#57)."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.constants import ActorType
from app.core.exceptions import (
    NotFoundError,
    PreconditionFailedError,
    PreconditionRequiredError,
    UnprocessableError,
)
from app.core.tenancy import TenantContext
from app.models.e_invoicing import EntityEInvoiceScope
from app.schemas.e_invoicing import EInvoiceScopeWrite
from app.services.e_invoicing_service import EInvoicingService


class FakeEntities:
    def __init__(self, entity: Any | None) -> None:
        self.entity = entity

    async def get(self, entity_id: uuid.UUID) -> Any | None:
        return self.entity

    get_for_update = get


class FakeScopes:
    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, str], EntityEInvoiceScope] = {}

    async def for_entity(self, entity_id: uuid.UUID) -> list[EntityEInvoiceScope]:
        return [r for (e, _), r in self.rows.items() if e == entity_id]

    async def get_scheme(
        self, entity_id: uuid.UUID, code: str, *, lock: bool = False
    ) -> EntityEInvoiceScope | None:
        return self.rows.get((entity_id, code))

    async def add(self, row: EntityEInvoiceScope) -> EntityEInvoiceScope:
        row.version = 1
        self.rows[(row.entity_id, row.scheme_code)] = row
        return row

    async def flush(self) -> None: ...

    async def refresh(self, row: object) -> None: ...


class Sink:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, ctx: object, **kw: Any) -> None:
        self.calls.append(kw)

    append = record


def make(country: str = "IN", *, scope: frozenset[uuid.UUID] | None = None) -> tuple[Any, ...]:
    entity = SimpleNamespace(
        id=uuid.uuid4(), code="IN", country=country, archived_at=None, timezone="UTC"
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM, entity_scope=scope)
    scopes, audit, events = FakeScopes(), Sink(), Sink()
    service = EInvoicingService(
        ctx,
        entities=FakeEntities(entity),  # type: ignore[arg-type]
        scopes=scopes,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
    )
    return service, entity, scopes, audit, events


async def test_list_merges_pack_schemes_with_rows() -> None:
    service, entity, _, _, _ = make()
    before = (await service.list(entity.id)).items
    irn = next(i for i in before if i.scheme_code == "IRN")
    assert irn.in_scope is None
    assert irn.version is None
    assert irn.phases
    await service.put(
        entity.id,
        "irn",
        EInvoiceScopeWrite(in_scope=True, since=date(2023, 8, 1)),
        expected_version=None,
    )
    after = (await service.list(entity.id)).items
    assert next(i for i in after if i.scheme_code == "IRN").in_scope is True


async def test_put_audits_once_and_skips_identical_writes() -> None:
    service, entity, _, audit, events = make()
    body = EInvoiceScopeWrite(in_scope=True, since=date(2023, 8, 1), basis="turnover")
    first = await service.put(entity.id, "IRN", body, expected_version=None)
    assert first.version == 1
    assert len(audit.calls) == 1
    assert len(events.calls) == 1
    assert events.calls[0]["type"] == "entity.e_invoicing_changed"
    again = await service.put(entity.id, "IRN", body, expected_version=1)
    assert again.version == 1
    assert len(audit.calls) == 1
    changed = await service.put(
        entity.id, "IRN", EInvoiceScopeWrite(in_scope=False), expected_version=1
    )
    assert changed.version == 2
    assert len(events.calls) == 2


async def test_put_needs_if_match_once_a_row_exists_and_rejects_stale() -> None:
    service, entity, _, _, _ = make()
    body = EInvoiceScopeWrite(in_scope=True, since=date(2023, 8, 1))
    await service.put(entity.id, "IRN", body, expected_version=None)
    with pytest.raises(PreconditionRequiredError):
        await service.put(entity.id, "IRN", body, expected_version=None)
    with pytest.raises(PreconditionFailedError):
        await service.put(entity.id, "IRN", body, expected_version=9)


async def test_unknown_scheme_and_pack_without_schemes() -> None:
    service, entity, _, _, _ = make()
    with pytest.raises(UnprocessableError) as err:
        await service.put(entity.id, "XX", EInvoiceScopeWrite(in_scope=True), expected_version=None)
    assert err.value.details["code"] == "e_invoice_scheme_unknown"
    bare, bare_entity, _, _, _ = make("NZ")
    assert (await bare.list(bare_entity.id)).items == []


async def test_in_scope_only_for_a_started_yes() -> None:
    service, entity, _, _, _ = make()
    assert await service.in_scope(entity.id, "IRN", date(2024, 1, 1)) is False
    await service.put(
        entity.id,
        "IRN",
        EInvoiceScopeWrite(in_scope=True, since=date(2023, 8, 1)),
        expected_version=None,
    )
    assert await service.in_scope(entity.id, "IRN", date(2023, 7, 31)) is False
    assert await service.in_scope(entity.id, "irn", date(2023, 8, 1)) is True
    with pytest.raises(UnprocessableError) as err:
        await service.put(entity.id, "IRN", EInvoiceScopeWrite(in_scope=True), expected_version=1)
    assert err.value.details["code"] == "e_invoice_since_required"
    await service.put(entity.id, "IRN", EInvoiceScopeWrite(in_scope=False), expected_version=1)
    assert await service.in_scope(entity.id, "IRN", date(2030, 1, 1)) is False


async def test_entity_outside_the_members_scope_is_not_found() -> None:
    service, entity, _, _, _ = make(scope=frozenset({uuid.uuid4()}))
    with pytest.raises(NotFoundError):
        await service.list(entity.id)
