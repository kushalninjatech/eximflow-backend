"""Customs jobs, checklists and declarations (ADR 0098), tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.customs_constants import CheckResult, CustomsDeclarationStatus, FindingDecision
from app.models.customs import (
    CustomsChecklist,
    CustomsChecklistFinding,
    CustomsDeclaration,
    CustomsDeclarationEvent,
    CustomsDeclarationLine,
    CustomsJob,
    CustomsJobCharge,
)
from app.models.document import Document
from app.models.party import Party
from app.models.product import Product
from app.models.reference import Country
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


class CustomsJobRepository(BaseRepository[CustomsJob]):
    model = CustomsJob

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, lock: bool = False
    ) -> CustomsJob | None:
        stmt = select(CustomsJob).where(CustomsJob.shipment_id == shipment_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class CustomsJobChargeRepository(BaseRepository[CustomsJobCharge]):
    model = CustomsJobCharge

    async def for_job(self, job_id: uuid.UUID) -> builtins.list[CustomsJobCharge]:
        stmt = (
            select(CustomsJobCharge)
            .where(CustomsJobCharge.job_id == job_id)
            .order_by(CustomsJobCharge.position)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, job_id: uuid.UUID, rows: Sequence[CustomsJobCharge]) -> None:
        await self.db.execute(delete(CustomsJobCharge).where(CustomsJobCharge.job_id == job_id))
        self.db.add_all(rows)
        await self.db.flush()


class CustomsChecklistRepository(BaseRepository[CustomsChecklist]):
    model = CustomsChecklist

    async def for_job(self, job_id: uuid.UUID) -> builtins.list[CustomsChecklist]:
        stmt = (
            select(CustomsChecklist)
            .where(CustomsChecklist.job_id == job_id)
            .order_by(CustomsChecklist.version_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def latest(self, job_id: uuid.UUID) -> CustomsChecklist | None:
        stmt = (
            select(CustomsChecklist)
            .where(CustomsChecklist.job_id == job_id)
            .order_by(CustomsChecklist.version_no.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_version(self, job_id: uuid.UUID, version_no: int) -> CustomsChecklist | None:
        stmt = (
            select(CustomsChecklist)
            .where(CustomsChecklist.job_id == job_id, CustomsChecklist.version_no == version_no)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # --- #647 checklist check: the approve guard
    async def open_blocking_findings(self, checklist_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """Blocking findings of the version nobody settled (undecided, or asked of the broker)."""
        f = CustomsChecklistFinding
        stmt = (
            select(f.id)
            .where(
                f.checklist_id == checklist_id,
                f.result == CheckResult.BLOCKING.value,
                or_(f.decision.is_(None), f.decision == FindingDecision.ASK_BROKER.value),
            )
            .order_by(f.id)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class DeclarationFilters:
    type_code: str | None = None
    status: str | None = None
    shipment_id: uuid.UUID | None = None
    country: str | None = None


class CustomsDeclarationRepository(BaseRepository[CustomsDeclaration]):
    model = CustomsDeclaration

    async def locked(self, declaration_id: uuid.UUID) -> CustomsDeclaration | None:
        stmt = (
            select(CustomsDeclaration)
            .where(CustomsDeclaration.id == declaration_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: DeclarationFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[CustomsDeclaration], str | None]:
        stmt = select(CustomsDeclaration)
        if filters.type_code:
            stmt = stmt.where(CustomsDeclaration.type_code == filters.type_code)
        if filters.status:
            stmt = stmt.where(CustomsDeclaration.status == filters.status)
        if filters.shipment_id is not None:
            stmt = stmt.where(CustomsDeclaration.shipment_id == filters.shipment_id)
        if filters.country:
            stmt = stmt.where(CustomsDeclaration.country == filters.country)
        return await self.page(
            stmt,
            sort=[CustomsDeclaration.created_at, CustomsDeclaration.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[CustomsDeclaration]:
        """A shipment's declarations, oldest first (the money module reads these: ADR 0098)."""
        stmt = (
            select(CustomsDeclaration)
            .where(CustomsDeclaration.shipment_id == shipment_id)
            .order_by(CustomsDeclaration.created_at, CustomsDeclaration.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def number_taken(
        self,
        *,
        country: str,
        type_code: str,
        number: str,
        declaration_date: date,
        exclude: uuid.UUID | None,
    ) -> bool:
        stmt = select(func.count(CustomsDeclaration.id)).where(
            CustomsDeclaration.country == country,
            CustomsDeclaration.type_code == type_code,
            CustomsDeclaration.number == number,
            CustomsDeclaration.declaration_date == declaration_date,
            CustomsDeclaration.status != CustomsDeclarationStatus.CANCELLED.value,
        )
        if exclude is not None:
            stmt = stmt.where(CustomsDeclaration.id != exclude)
        return int((await self.db.execute(stmt)).scalar_one()) > 0


class CustomsDeclarationLineRepository(BaseRepository[CustomsDeclarationLine]):
    model = CustomsDeclarationLine

    async def for_declarations(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[CustomsDeclarationLine]]:
        out: dict[uuid.UUID, builtins.list[CustomsDeclarationLine]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(CustomsDeclarationLine)
            .where(CustomsDeclarationLine.declaration_id.in_(list(ids)))
            .order_by(CustomsDeclarationLine.declaration_id, CustomsDeclarationLine.line_no)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.declaration_id].append(row)
        return out

    async def replace(
        self, declaration_id: uuid.UUID, rows: Sequence[CustomsDeclarationLine]
    ) -> None:
        await self.db.execute(
            delete(CustomsDeclarationLine).where(
                CustomsDeclarationLine.declaration_id == declaration_id
            )
        )
        self.db.add_all(rows)
        await self.db.flush()


class CustomsDeclarationEventRepository(BaseRepository[CustomsDeclarationEvent]):
    model = CustomsDeclarationEvent

    async def for_declarations(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[CustomsDeclarationEvent]]:
        out: dict[uuid.UUID, builtins.list[CustomsDeclarationEvent]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(CustomsDeclarationEvent)
            .where(CustomsDeclarationEvent.declaration_id.in_(list(ids)))
            .order_by(
                CustomsDeclarationEvent.declaration_id,
                CustomsDeclarationEvent.occurred_on,
                CustomsDeclarationEvent.id,
            )
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.declaration_id].append(row)
        return out


@dataclass(frozen=True)
class ShipmentFacts:
    id: uuid.UUID
    ref: str
    trade_direction: str
    origin_country: str | None
    destination_country: str | None
    lc_id: uuid.UUID | None
    status: str
    # The legal entity the shipment belongs to (ADR 0130).
    entity_id: uuid.UUID | None = None


class CustomsLookupRepository:
    """Read-only checks on records other modules own (shipments, parties, documents, products)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        stmt = select(
            Shipment.id,
            Shipment.ref,
            Shipment.trade_direction,
            Shipment.origin_country,
            Shipment.destination_country,
            Shipment.lc_id,
            Shipment.status,
            Shipment.entity_id,
        ).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        row = (await self.db.execute(stmt)).one_or_none()
        return ShipmentFacts(*row) if row is not None else None

    async def shipment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(list(ids)))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def party(self, party_id: uuid.UUID) -> Party | None:
        return await self.db.get(Party, party_id)

    async def party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(list(ids))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def documents(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Existing documents among `ids`, with their file names."""
        if not ids:
            return {}
        stmt = select(Document.id, Document.original_filename).where(Document.id.in_(list(ids)))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def missing_products(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        stmt = select(Product.id).where(Product.id.in_(list(ids)))
        found = set((await self.db.execute(stmt)).scalars())
        return set(ids) - found

    async def country_currency(self, iso2: str) -> str | None:
        """The country's own currency (reference data), for countries without a deep pack."""
        stmt = select(Country.default_currency).where(Country.iso2 == iso2)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def tenant_country(self, tenant_id: uuid.UUID) -> str | None:
        stmt = select(Tenant.country).where(Tenant.id == tenant_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()


# --- #647 checklist check (ADR 0720)
class CustomsChecklistFindingRepository(BaseRepository[CustomsChecklistFinding]):
    model = CustomsChecklistFinding

    async def for_checklist(
        self, checklist_id: uuid.UUID
    ) -> builtins.list[CustomsChecklistFinding]:
        stmt = select(CustomsChecklistFinding).where(
            CustomsChecklistFinding.checklist_id == checklist_id
        )
        return list((await self.db.execute(stmt)).scalars())

    async def locked(
        self, checklist_id: uuid.UUID, finding_id: uuid.UUID
    ) -> CustomsChecklistFinding | None:
        stmt = (
            select(CustomsChecklistFinding)
            .where(
                CustomsChecklistFinding.id == finding_id,
                CustomsChecklistFinding.checklist_id == checklist_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def delete_ids(self, ids: Sequence[uuid.UUID]) -> None:
        """Findings the comparison no longer produces (no customer record: derived rows)."""
        if not ids:
            return
        await self.db.execute(
            delete(CustomsChecklistFinding).where(CustomsChecklistFinding.id.in_(list(ids)))
        )
        await self.db.flush()

    def add_all(self, rows: Sequence[CustomsChecklistFinding]) -> None:
        self.db.add_all(rows)
