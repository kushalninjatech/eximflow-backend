"""Payment terms catalogue (SET-10; ADR 0078).

Parties point at a term as their default; quotations and sales orders keep the term's id plus a
snapshot taken when it was set (`PaymentTermSnapshots`), so editing or archiving a catalogue entry
never changes a document already drafted or sent.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.access_constants import PaymentTermKind, PaymentTermTrigger
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_terms import TermComponent, advance_percent, credit_days, describe
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.company import PaymentTerm
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import Dependents
from app.repositories.company import PaymentTermRepository
from app.schemas.company import (
    PaymentTermComponentIn,
    PaymentTermComponentRead,
    PaymentTermCreate,
    PaymentTermRead,
    PaymentTermSnapshot,
    PaymentTermUpdate,
)
from app.schemas.pagination import Page
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents

SUBJECT = "payment_term"


def _components_json(components: list[PaymentTermComponentIn]) -> list[dict[str, Any]]:
    return [
        {
            "kind": c.kind.value,
            "percent": format(c.percent.normalize(), "f"),
            "days": c.days,
            "trigger": c.trigger.value if c.trigger else None,
            "label": c.label,
        }
        for c in components
    ]


def stored_components(rows: list[dict[str, Any]]) -> list[TermComponent]:
    return [
        TermComponent(
            kind=PaymentTermKind(str(r["kind"])),
            percent=Decimal(str(r["percent"])),
            days=int(r["days"]) if r.get("days") is not None else None,
            trigger=PaymentTermTrigger(str(r["trigger"])) if r.get("trigger") else None,
            label=str(r["label"]) if r.get("label") else None,
        )
        for r in rows
    ]


def _component_reads(rows: list[dict[str, Any]]) -> list[PaymentTermComponentRead]:
    return [
        PaymentTermComponentRead(
            kind=c.kind,
            percent=format(c.percent.normalize(), "f"),
            days=c.days,
            trigger=c.trigger,
            label=c.label,
        )
        for c in stored_components(rows)
    ]


def term_read(term: PaymentTerm) -> PaymentTermRead:
    comps = stored_components(term.components)
    return PaymentTermRead(
        id=term.id,
        name=term.name,
        components=_component_reads(term.components),
        description=term.description,
        advance_percent=format(advance_percent(comps).normalize(), "f"),
        credit_days=credit_days(comps),
        archived_at=term.archived_at,
        version=term.version,
        created_at=term.created_at,
        updated_at=term.updated_at,
    )


def snapshot_of(term: PaymentTerm) -> PaymentTermSnapshot:
    return PaymentTermSnapshot(
        id=term.id,
        name=term.name,
        description=term.description,
        components=_component_reads(term.components),
        version=term.version,
        taken_at=clock.now(),
    )


class PaymentTermSnapshots:
    """Resolves a payment term id into the snapshot a transaction stores."""

    def __init__(self, terms: PaymentTermRepository) -> None:
        self._terms = terms

    async def snapshot(self, term_id: uuid.UUID) -> PaymentTermSnapshot:
        term = await self._terms.get(term_id)
        if term is None:
            raise UnprocessableError(
                copy.PAYMENT_TERMS["not_found"], details={"code": "payment_term_not_found"}
            )
        if term.archived_at is not None:
            raise UnprocessableError(
                copy.PAYMENT_TERMS["archived_term"].format(name=term.name),
                details={"code": "payment_term_archived"},
            )
        return snapshot_of(term)

    async def apply(self, values: dict[str, Any]) -> None:
        """Fill `payment_term_snapshot` (and the printed `payment_terms` wording when none was
        given) for a create/update dict that sets `payment_term_id`."""
        if "payment_term_id" not in values:
            return
        term_id = values["payment_term_id"]
        if term_id is None:
            values["payment_term_snapshot"] = None
            return
        snap = await self.snapshot(term_id)
        values["payment_term_snapshot"] = snap.model_dump(mode="json")
        if not values.get("payment_terms"):
            values["payment_terms"] = snap.description


class PaymentTermService:
    def __init__(
        self,
        ctx: TenantContext,
        terms: PaymentTermRepository,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._terms = terms
        self._audit = audit
        self._events = events
        self._permissions = permissions

    async def list(
        self,
        *,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PaymentTermRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._terms.search(
            q=q, include_archived=include_archived, cursor=cursor, limit=limit
        )
        return Page(items=[term_read(t) for t in rows], next_cursor=next_cursor)

    async def get(self, term_id: uuid.UUID) -> PaymentTermRead:
        return term_read(await self._require(term_id))

    async def create(self, data: PaymentTermCreate) -> PaymentTermRead:
        await self._check_name(data.name, exclude=None)
        components = [c.to_component() for c in data.components]
        term = await self._terms.add(
            PaymentTerm(
                tenant_id=self._ctx.tenant_id,
                name=data.name.strip(),
                components=_components_json(data.components),
                description=data.description or describe(components),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(term, AuditAction.CREATE, "added", "created", None)
        return term_read(term)

    async def update(
        self, term_id: uuid.UUID, data: PaymentTermUpdate, *, expected_version: int
    ) -> PaymentTermRead:
        term = await self._require(term_id, lock=True)
        ensure_version(expected_version, term.version)
        before = term_read(term).model_dump(mode="json")
        changes = data.model_dump(exclude_unset=True)
        if "name" in changes:
            await self._check_name(changes["name"], exclude=term.id)
            term.name = changes["name"].strip()
        if data.components is not None:
            term.components = _components_json(data.components)
            if "description" not in changes:
                term.description = describe([c.to_component() for c in data.components])
        if "description" in changes:
            term.description = changes["description"] or describe(
                stored_components(term.components)
            )
        term.version += 1
        term.updated_by = self._ctx.actor_id
        await self._terms.flush()
        await self._terms.refresh(term)
        read = term_read(term)
        diff = changes_between(before, read.model_dump(mode="json"))
        for noise in ("version", "updated_at"):
            diff.pop(noise, None)
        if diff:
            await self._log(term, AuditAction.UPDATE, "updated", "updated", diff)
        return read

    async def archive(self, term_id: uuid.UUID, *, expected_version: int) -> None:
        term = await self._require(term_id, lock=True)
        ensure_version(expected_version, term.version)
        using, names = await self._terms.parties_using(term.id)
        # The archive refusal of ADR 0074 (`has_dependents`; W-04 lists the parties).
        ensure_no_dependents(
            [Dependents(SubjectType.PARTY, using, names)] if using else [],
            message=copy.PAYMENT_TERMS["in_use"].format(count=using),
        )
        term.archived_at = clock.now()
        term.version += 1
        term.updated_by = self._ctx.actor_id
        await self._terms.flush()
        await self._log(term, AuditAction.DELETE, "archived", "archived", None)

    async def _check_name(self, name: str, *, exclude: uuid.UUID | None) -> None:
        if await self._terms.by_name(name, exclude=exclude) is not None:
            raise ConflictError(
                copy.PAYMENT_TERMS["name_taken"].format(name=name.strip()),
                details={"code": "payment_term_name_taken"},
            )

    async def _require(self, term_id: uuid.UUID, *, lock: bool = False) -> PaymentTerm:
        term = await self._terms.get_live(term_id, lock=lock)
        if term is None:
            raise NotFoundError(copy.PAYMENT_TERMS["not_found"])
        return term

    async def _log(
        self,
        term: PaymentTerm,
        action: AuditAction,
        copy_key: str,
        event: str,
        diff: dict[str, Any] | None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=term.id,
            summary=copy.PAYMENT_TERMS[copy_key].format(name=term.name)[:500],
            changes=diff,
        )
        await self._events.append(
            self._ctx,
            type=f"{SUBJECT}.{event}",
            subject_type=SUBJECT,
            subject_id=term.id,
            payload={"name": term.name},
        )
