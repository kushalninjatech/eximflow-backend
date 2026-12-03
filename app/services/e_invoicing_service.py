"""Which e-invoicing schemes a legal entity is in scope of (SET-04).

The pack declares the schemes (`get_pack(entity.country).e_invoice`); the tenant states, per
scheme, whether the entity is in scope, since when and why. No answer is not "in scope".
"""

from __future__ import annotations

import uuid
from datetime import date

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionRequiredError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.e_invoicing import EntityEInvoiceScope
from app.models.entity import LegalEntity
from app.packs.facts import EInvoiceScheme
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository
from app.repositories.entity import LegalEntityRepository
from app.schemas.e_invoicing import (
    EInvoicePhaseRead,
    EInvoiceScopeList,
    EInvoiceScopeRead,
    EInvoiceScopeWrite,
)
from app.services.record_support import jsonable

SUBJECT = "legal_entity"
EVENT = "entity.e_invoicing_changed"
_FIELDS = ("in_scope", "since", "basis")


def _schemes(entity: LegalEntity, on: date) -> list[EInvoiceScheme]:
    return [s for s in get_pack(entity.country).e_invoice if s.in_force(on)]


def _read(scheme: EInvoiceScheme, row: EntityEInvoiceScope | None) -> EInvoiceScopeRead:
    return EInvoiceScopeRead(
        scheme_code=scheme.code,
        scheme_name=scheme.name,
        issued_through=scheme.issued_through,
        phases=[
            EInvoicePhaseRead(
                starts=p.starts,
                scope=p.scope,
                threshold=None if p.threshold is None else format(p.threshold, "f"),
                currency=p.currency,
            )
            for p in scheme.phases
        ],
        status=scheme.status.value,
        in_scope=None if row is None else row.in_scope,
        since=None if row is None else row.since,
        basis=None if row is None else row.basis,
        version=None if row is None else row.version,
    )


class EInvoicingService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        entities: LegalEntityRepository,
        scopes: EntityEInvoiceScopeRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._entities = entities
        self._scopes = scopes
        self._audit = audit
        self._events = events

    async def list(self, entity_id: uuid.UUID) -> EInvoiceScopeList:
        entity = await self._visible(entity_id)
        rows = {r.scheme_code: r for r in await self._scopes.for_entity(entity.id)}
        today = clock.now().date()
        return EInvoiceScopeList(
            items=[_read(s, rows.get(s.code)) for s in _schemes(entity, today)]
        )

    async def put(
        self,
        entity_id: uuid.UUID,
        scheme_code: str,
        data: EInvoiceScopeWrite,
        *,
        expected_version: int | None,
    ) -> EInvoiceScopeRead:
        entity = await self._visible(entity_id)
        code = scheme_code.strip().upper()
        scheme = next((s for s in _schemes(entity, clock.now().date()) if s.code == code), None)
        if scheme is None:
            raise UnprocessableError(
                copy.E_INVOICING["scheme_unknown"].format(code=scheme_code),
                details={"code": "e_invoice_scheme_unknown"},
            )
        if entity.archived_at is not None:
            raise ConflictError(copy.ENTITIES["archived"], details={"code": "subject_archived"})
        # Serialises two first answers for the same scheme (the unique index is the backstop).
        await self._entities.get_for_update(entity.id)
        row = await self._scopes.get_scheme(entity.id, code, lock=True)
        values = data.model_dump()
        if row is None:
            row = EntityEInvoiceScope(
                tenant_id=self._ctx.tenant_id,
                entity_id=entity.id,
                scheme_code=code,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
            await self._scopes.add(row)
            diff = changes_between({}, values, fields=_FIELDS)
        else:
            if expected_version is None:
                raise PreconditionRequiredError("Send the If-Match header from your last read.")
            ensure_version(expected_version, row.version)
            before = {f: getattr(row, f) for f in _FIELDS}
            for field, value in values.items():
                setattr(row, field, value)
            diff = changes_between(before, values, fields=_FIELDS)
            if diff:
                row.version += 1
                row.updated_by = self._ctx.actor_id
                await self._scopes.flush()
        await self._scopes.refresh(row)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=entity.id,
                summary=copy.E_INVOICING["changed"].format(code=entity.code, scheme=code)[:500],
                changes={k: {a: jsonable(b) for a, b in v.items()} for k, v in diff.items()},
            )
            await self._events.append(
                self._ctx,
                type=EVENT,
                subject_type=SUBJECT,
                subject_id=entity.id,
                payload={"code": entity.code, "scheme_code": code, "in_scope": row.in_scope},
            )
        return _read(scheme, row)

    async def in_scope(self, entity_id: uuid.UUID, scheme_code: str, on: date) -> bool:
        """True only for a stated answer of in scope that has started by `on`."""
        row = await self._scopes.get_scheme(entity_id, scheme_code.strip().upper())
        return row is not None and row.in_scope and row.since is not None and row.since <= on

    async def _visible(self, entity_id: uuid.UUID) -> LegalEntity:
        scope = self._ctx.entity_scope
        entity = await self._entities.get(entity_id)
        if entity is None or (scope is not None and entity.id not in scope):
            raise NotFoundError(copy.ENTITIES["not_found"], context={"id": str(entity_id)})
        return entity
