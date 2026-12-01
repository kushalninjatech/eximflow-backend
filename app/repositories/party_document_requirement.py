"""Per-buyer document rules (ADR 0093): tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select

from app.core.shipment_constants import ACTIVE_STATUSES
from app.models.party_document_requirement import PartyDocumentRequirement
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class PartyDocumentRequirementRepository(BaseRepository[PartyDocumentRequirement]):
    model = PartyDocumentRequirement

    async def for_party(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[PartyDocumentRequirement]:
        stmt = select(PartyDocumentRequirement).where(PartyDocumentRequirement.party_id == party_id)
        if not include_archived:
            stmt = stmt.where(PartyDocumentRequirement.archived_at.is_(None))
        stmt = stmt.order_by(
            PartyDocumentRequirement.document_type_code, PartyDocumentRequirement.id
        )
        return list((await self.db.execute(stmt)).scalars())

    async def live_for_party(self, party_id: uuid.UUID) -> builtins.list[PartyDocumentRequirement]:
        """Live, active rules: what the rule-pack engine applies to the buyer's shipments."""
        stmt = (
            select(PartyDocumentRequirement)
            .where(
                PartyDocumentRequirement.party_id == party_id,
                PartyDocumentRequirement.archived_at.is_(None),
                PartyDocumentRequirement.is_active.is_(True),
            )
            .order_by(PartyDocumentRequirement.document_type_code, PartyDocumentRequirement.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_party(
        self, party_id: uuid.UUID, rule_id: uuid.UUID, *, lock: bool = False
    ) -> PartyDocumentRequirement | None:
        stmt = select(PartyDocumentRequirement).where(
            PartyDocumentRequirement.id == rule_id, PartyDocumentRequirement.party_id == party_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_code_taken(
        self, party_id: uuid.UUID, code: str, *, except_id: uuid.UUID | None = None
    ) -> bool:
        stmt = select(PartyDocumentRequirement.id).where(
            PartyDocumentRequirement.party_id == party_id,
            PartyDocumentRequirement.document_type_code == code,
            PartyDocumentRequirement.archived_at.is_(None),
        )
        if except_id is not None:
            stmt = stmt.where(PartyDocumentRequirement.id != except_id)
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def open_shipments_of(self, customer_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """The customer's open and on-hold shipments (their checklists follow the rules)."""
        stmt = (
            select(Shipment.id)
            .where(
                Shipment.customer_id == customer_id,
                Shipment.archived_at.is_(None),
                Shipment.status.in_([s.value for s in ACTIVE_STATUSES]),
            )
            .order_by(Shipment.id)
        )
        return list((await self.db.execute(stmt)).scalars())
