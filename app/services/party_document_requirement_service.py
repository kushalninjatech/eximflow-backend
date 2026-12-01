"""Per-buyer document rules (PTY-03f, PTY-08; ADR 0093).

A customer's rules say which documents they want and how (originals and copies, wording,
legalisation, labelling), optionally under rule-pack conditions (mode, payment method, Incoterm…).
They are master data of the party: audited on the party, archived not deleted (ADR 0074). The
rule-pack engine reads them as a `buyer` pack for that customer's shipments; after every change the
customer's open shipments recompute their checklist (each through `ShipmentCoordinator`, which
writes only when something changed).
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.party_document_requirement import PartyDocumentRequirement
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import PartyRepository
from app.repositories.party_document_requirement import PartyDocumentRequirementRepository
from app.schemas.shipment_execution import (
    PartyDocumentRequirementCreate,
    PartyDocumentRequirementRead,
    PartyDocumentRequirementUpdate,
    PartyDocumentRequirementWrite,
)
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import RequirementsRefreshRequested
from app.services.subject_access import ensure_not_archived

SUBJECT = "party"
_ENUMS = ("level", "needed_by_stage", "provider", "legalisation")


def read(row: PartyDocumentRequirement) -> PartyDocumentRequirementRead:
    out = PartyDocumentRequirementRead.model_validate(row)
    name = copy.DOCUMENT_TYPES.get(row.document_type_code, row.document_type_code)
    return out.model_copy(update={"document_type_name": row.name or name})


def _values(
    data: PartyDocumentRequirementCreate | PartyDocumentRequirementUpdate,
) -> dict[str, Any]:
    """Column values: every field of a create (defaults included), the fields sent on update."""
    partial = isinstance(data, PartyDocumentRequirementUpdate)
    values = data.model_dump(exclude_unset=partial, exclude={"conditions"})
    for key in _ENUMS:
        if values.get(key) is not None:
            values[key] = values[key].value
    if "conditions" in data.model_fields_set and data.conditions is not None:
        values["conditions"] = data.conditions.model_dump(mode="json", exclude_defaults=True)
    return values


class PartyDocumentRequirementService:
    def __init__(
        self,
        ctx: TenantContext,
        rules: PartyDocumentRequirementRepository,
        parties: PartyRepository,
        audit: AuditRepository,
        events: EventRepository,
        coordinator: ShipmentCoordinator,
        *,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._rules = rules
        self._parties = parties
        self._audit = audit
        self._events = events
        self._coordinator = coordinator
        self._permissions = permissions

    async def list(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[PartyDocumentRequirementRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._party(party_id)
        rows = await self._rules.for_party(party_id, include_archived=include_archived)
        return [read(r) for r in rows]

    async def create(
        self, party_id: uuid.UUID, data: PartyDocumentRequirementCreate
    ) -> PartyDocumentRequirementWrite:
        await self._party(party_id, write=True)
        code = data.document_type_code
        if await self._rules.live_code_taken(party_id, code):
            raise ConflictError(
                copy.EXECUTION["buyer_rule_exists"],
                details={"code": "document_requirement_exists", "document_type_code": code},
            )
        values = _values(data)
        values.setdefault("conditions", {})
        row = await self._rules.add(
            PartyDocumentRequirement(
                tenant_id=self._ctx.tenant_id,
                party_id=party_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._record(
            row,
            AuditAction.UPDATE,
            f"Document rule {code} added",
            {f"document_requirement.{row.id}": {"from": None, "to": code}},
            "party.document_requirement_added",
        )
        return PartyDocumentRequirementWrite(
            rule=read(row), shipments_refreshed=await self._refresh(party_id)
        )

    async def update(
        self,
        party_id: uuid.UUID,
        rule_id: uuid.UUID,
        data: PartyDocumentRequirementUpdate,
        *,
        expected_version: int,
    ) -> PartyDocumentRequirementWrite:
        row = await self._live_rule(party_id, rule_id, expected_version=expected_version)
        values = _values(data)
        before = {k: jsonable(getattr(row, k)) for k in values}
        for key, value in values.items():
            setattr(row, key, value)
        diff = changes_between(before, {k: jsonable(getattr(row, k)) for k in values})
        if not diff:
            return PartyDocumentRequirementWrite(rule=read(row), shipments_refreshed=0)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._rules.flush()
        await self._rules.refresh(row)
        await self._record(
            row,
            AuditAction.UPDATE,
            f"Document rule {row.document_type_code} updated",
            {f"document_requirement.{row.id}.{k}": v for k, v in diff.items()},
            "party.document_requirement_updated",
        )
        return PartyDocumentRequirementWrite(
            rule=read(row), shipments_refreshed=await self._refresh(party_id)
        )

    async def archive(
        self, party_id: uuid.UUID, rule_id: uuid.UUID, *, expected_version: int
    ) -> PartyDocumentRequirementWrite:
        row = await self._live_rule(party_id, rule_id, expected_version=expected_version)
        now = clock.now()
        row.archived_at = now
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._rules.flush()
        await self._rules.refresh(row)
        await self._record(
            row,
            AuditAction.ARCHIVE,
            f"Document rule {row.document_type_code} archived",
            {f"document_requirement.{row.id}.archived_at": {"from": None, "to": now.isoformat()}},
            "party.document_requirement_archived",
        )
        return PartyDocumentRequirementWrite(
            rule=read(row), shipments_refreshed=await self._refresh(party_id)
        )

    # ---------------------------------------------------------------- helpers

    async def _party(self, party_id: uuid.UUID, *, write: bool = False) -> None:
        party = await (
            self._parties.get_for_update(party_id) if write else self._parties.get(party_id)
        )
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        if write:
            ensure_not_archived(party.archived_at)

    async def _live_rule(
        self, party_id: uuid.UUID, rule_id: uuid.UUID, *, expected_version: int
    ) -> PartyDocumentRequirement:
        # Order of answers (ADR 0074 A1): the record here (404), archived (409), version (412).
        await self._party(party_id, write=True)
        row = await self._rules.get_for_party(party_id, rule_id, lock=True)
        if row is None:
            raise NotFoundError(copy.EXECUTION["buyer_rule_not_found"])
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        return row

    async def _record(
        self,
        row: PartyDocumentRequirement,
        action: AuditAction,
        summary: str,
        changes: dict[str, Any],
        event: str,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.party_id,
            summary=summary,
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=row.party_id,
            payload={
                "document_requirement_id": str(row.id),
                "document_type_code": row.document_type_code,
            },
        )

    async def _refresh(self, party_id: uuid.UUID) -> int:
        """Recompute the checklist of the customer's open shipments; how many changed."""
        changed = 0
        for shipment_id in await self._rules.open_shipments_of(party_id):
            try:
                result = await self._coordinator.apply(shipment_id, RequirementsRefreshRequested())
            except (ConflictError, NotFoundError):  # pragma: no cover - closed meanwhile
                continue
            changed += int(result.changed)
        return changed
