"""Data access for the import side (ADR 0283): pre-alerts, advance filings and duty lines.

Tenant-scoped by RLS like every repository. Each exposes `get` (from `BaseRepository`), a full list
for its parent (a shipment's pre-alerts and filings are a handful; a declaration's duty lines are
its lines times its levies) and a keyset `page`. Archived pre-alerts and filings are hidden unless
asked for; the caller checks the permission to see them (`ensure_can_see_archived`).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select

from app.models.customs import CustomsDeclarationLine
from app.models.import_side import AdvanceFilingRecord, CustomsDutyLine, ShipmentPreAlert
from app.repositories.base import BaseRepository


class ShipmentPreAlertRepository(BaseRepository[ShipmentPreAlert]):
    model = ShipmentPreAlert

    async def list_for_shipment(
        self, shipment_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[ShipmentPreAlert]:
        """Newest first."""
        stmt = select(ShipmentPreAlert).where(ShipmentPreAlert.shipment_id == shipment_id)
        if not include_archived:
            stmt = stmt.where(ShipmentPreAlert.archived_at.is_(None))
        stmt = stmt.order_by(ShipmentPreAlert.received_at.desc(), ShipmentPreAlert.id.desc())
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[ShipmentPreAlert], str | None]:
        """A page of pre-alerts, newest received first."""
        stmt = select(ShipmentPreAlert)
        if shipment_id is not None:
            stmt = stmt.where(ShipmentPreAlert.shipment_id == shipment_id)
        if not include_archived:
            stmt = stmt.where(ShipmentPreAlert.archived_at.is_(None))
        return await self.page(
            stmt,
            sort=[ShipmentPreAlert.received_at, ShipmentPreAlert.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class AdvanceFilingRepository(BaseRepository[AdvanceFilingRecord]):
    model = AdvanceFilingRecord

    async def list_for_shipment(
        self, shipment_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[AdvanceFilingRecord]:
        """Soonest deadline first; filings whose deadline isn't known yet last."""
        stmt = select(AdvanceFilingRecord).where(AdvanceFilingRecord.shipment_id == shipment_id)
        if not include_archived:
            stmt = stmt.where(AdvanceFilingRecord.archived_at.is_(None))
        stmt = stmt.order_by(
            AdvanceFilingRecord.due_at.asc().nulls_last(),
            AdvanceFilingRecord.code,
            AdvanceFilingRecord.variant,
            AdvanceFilingRecord.id,
        )
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        statuses: Sequence[str] | None = None,
        due_before: datetime | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[AdvanceFilingRecord], str | None]:
        """A page of filings across shipments, oldest record first. `due_before` keeps only
        filings with a known deadline before that time."""
        stmt = select(AdvanceFilingRecord)
        if shipment_id is not None:
            stmt = stmt.where(AdvanceFilingRecord.shipment_id == shipment_id)
        if statuses:
            stmt = stmt.where(AdvanceFilingRecord.status.in_(statuses))
        if due_before is not None:
            stmt = stmt.where(AdvanceFilingRecord.due_at < due_before)
        if not include_archived:
            stmt = stmt.where(AdvanceFilingRecord.archived_at.is_(None))
        return await self.page(
            stmt,
            sort=[AdvanceFilingRecord.created_at, AdvanceFilingRecord.id],
            cursor=cursor,
            limit=limit,
        )


class CustomsDutyLineRepository(BaseRepository[CustomsDutyLine]):
    model = CustomsDutyLine

    async def list_for_line(self, declaration_line_id: uuid.UUID) -> builtins.list[CustomsDutyLine]:
        """In levy order."""
        stmt = (
            select(CustomsDutyLine)
            .where(CustomsDutyLine.declaration_line_id == declaration_line_id)
            .order_by(CustomsDutyLine.position, CustomsDutyLine.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def list_for_declaration(
        self, declaration_id: uuid.UUID
    ) -> builtins.list[CustomsDutyLine]:
        """Every duty line of a declaration, by line number then levy order, in one query."""
        stmt = (
            select(CustomsDutyLine)
            .join(
                CustomsDeclarationLine,
                CustomsDeclarationLine.id == CustomsDutyLine.declaration_line_id,
            )
            .where(CustomsDeclarationLine.declaration_id == declaration_id)
            .order_by(CustomsDeclarationLine.line_no, CustomsDutyLine.position, CustomsDutyLine.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        declaration_id: uuid.UUID,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[CustomsDutyLine], str | None]:
        """A page of a declaration's duty lines, grouped by declaration line in levy order.

        The groups come in declaration-line *id* order, not `line_no` order as in
        `list_for_declaration`: `BaseRepository.page` builds the keyset cursor from the paged
        model's own columns, and `line_no` lives on the joined `CustomsDeclarationLine`. A screen
        that shows duties by line number uses `list_for_declaration` (a declaration's duty lines
        are its lines times its levies, so one query is enough); this page is for exports and
        sync that only need every row once.
        """
        stmt = (
            select(CustomsDutyLine)
            .join(
                CustomsDeclarationLine,
                CustomsDeclarationLine.id == CustomsDutyLine.declaration_line_id,
            )
            .where(CustomsDeclarationLine.declaration_id == declaration_id)
        )
        return await self.page(
            stmt,
            sort=[
                CustomsDutyLine.declaration_line_id,
                CustomsDutyLine.position,
                CustomsDutyLine.id,
            ],
            cursor=cursor,
            limit=limit,
        )
