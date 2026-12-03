"""Data access for export controls (ADR 0284): classifications, licences, drawdowns and end-user
statements. Tenant-scoped by RLS; lists are keyset-paginated; a page of licences loads its
drawdowns and statements in one query each (no N+1)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from sqlalchemy import Select, or_, select

from app.models.export_controls import (
    EndUserStatement,
    ExportControlClassification,
    ExportLicence,
    ExportLicenceDrawdown,
)
from app.repositories.base import BaseRepository


class ExportControlClassificationRepository(BaseRepository[ExportControlClassification]):
    model = ExportControlClassification

    async def get_one(
        self, classification_id: uuid.UUID, *, lock: bool = False
    ) -> ExportControlClassification | None:
        stmt = select(ExportControlClassification).where(
            ExportControlClassification.id == classification_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_for(
        self, product_id: uuid.UUID, regime: str, *, lock: bool = False
    ) -> ExportControlClassification | None:
        """The product's live classification under `regime` (at most one, by the unique index)."""
        stmt = select(ExportControlClassification).where(
            ExportControlClassification.product_id == product_id,
            ExportControlClassification.regime == regime,
            ExportControlClassification.archived_at.is_(None),
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_products(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ExportControlClassification]]:
        """Live classifications of these products, by product, in regime order."""
        out: dict[uuid.UUID, builtins.list[ExportControlClassification]] = defaultdict(list)
        if not product_ids:
            return out
        stmt = (
            select(ExportControlClassification)
            .where(
                ExportControlClassification.product_id.in_(product_ids),
                ExportControlClassification.archived_at.is_(None),
            )
            .order_by(ExportControlClassification.regime, ExportControlClassification.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.product_id].append(row)
        return out

    async def search(
        self,
        *,
        product_id: uuid.UUID | None = None,
        regime: str | None = None,
        review_before: date | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[ExportControlClassification], str | None]:
        stmt: Select[ExportControlClassification] = select(ExportControlClassification)
        if not include_archived:
            stmt = stmt.where(ExportControlClassification.archived_at.is_(None))
        if product_id is not None:
            stmt = stmt.where(ExportControlClassification.product_id == product_id)
        if regime is not None:
            stmt = stmt.where(ExportControlClassification.regime == regime)
        if review_before is not None:
            stmt = stmt.where(ExportControlClassification.review_on < review_before)
        return await self.page(
            stmt,
            sort=[ExportControlClassification.created_at, ExportControlClassification.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class ExportLicenceRepository(BaseRepository[ExportLicence]):
    model = ExportLicence

    async def get_one(self, licence_id: uuid.UUID, *, lock: bool = False) -> ExportLicence | None:
        stmt = select(ExportLicence).where(ExportLicence.id == licence_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_number(self, regime: str, number: str) -> ExportLicence | None:
        stmt = select(ExportLicence).where(
            ExportLicence.regime == regime, ExportLicence.number == number
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        entity_id: uuid.UUID | None = None,
        regime: str | None = None,
        valid_on: date | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[ExportLicence], str | None]:
        stmt: Select[ExportLicence] = select(ExportLicence)
        if not include_archived:
            stmt = stmt.where(ExportLicence.archived_at.is_(None))
        if entity_id is not None:
            stmt = stmt.where(ExportLicence.entity_id == entity_id)
        if regime is not None:
            stmt = stmt.where(ExportLicence.regime == regime)
        if valid_on is not None:
            stmt = stmt.where(
                or_(ExportLicence.valid_from.is_(None), ExportLicence.valid_from <= valid_on),
                or_(ExportLicence.valid_to.is_(None), ExportLicence.valid_to >= valid_on),
            )
        return await self.page(
            stmt,
            sort=[ExportLicence.created_at, ExportLicence.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class ExportLicenceDrawdownRepository(BaseRepository[ExportLicenceDrawdown]):
    model = ExportLicenceDrawdown

    async def for_licences(
        self, licence_ids: Sequence[uuid.UUID], *, include_reversed: bool = True
    ) -> dict[uuid.UUID, builtins.list[ExportLicenceDrawdown]]:
        """Drawdowns of these licences, by licence, oldest first."""
        out: dict[uuid.UUID, builtins.list[ExportLicenceDrawdown]] = defaultdict(list)
        if not licence_ids:
            return out
        stmt = select(ExportLicenceDrawdown).where(
            ExportLicenceDrawdown.licence_id.in_(licence_ids)
        )
        if not include_reversed:
            stmt = stmt.where(ExportLicenceDrawdown.reversed_at.is_(None))
        stmt = stmt.order_by(ExportLicenceDrawdown.created_at, ExportLicenceDrawdown.id)
        for row in (await self.db.execute(stmt)).scalars():
            out[row.licence_id].append(row)
        return out

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[ExportLicenceDrawdown]:
        stmt = (
            select(ExportLicenceDrawdown)
            .where(ExportLicenceDrawdown.shipment_id == shipment_id)
            .order_by(ExportLicenceDrawdown.created_at, ExportLicenceDrawdown.id)
        )
        return list((await self.db.execute(stmt)).scalars())


class EndUserStatementRepository(BaseRepository[EndUserStatement]):
    model = EndUserStatement

    async def for_licences(
        self, licence_ids: Sequence[uuid.UUID], *, include_archived: bool = False
    ) -> dict[uuid.UUID, builtins.list[EndUserStatement]]:
        """Statements stored with these licences, by licence, oldest first."""
        out: dict[uuid.UUID, builtins.list[EndUserStatement]] = defaultdict(list)
        if not licence_ids:
            return out
        stmt = select(EndUserStatement).where(EndUserStatement.licence_id.in_(licence_ids))
        if not include_archived:
            stmt = stmt.where(EndUserStatement.archived_at.is_(None))
        stmt = stmt.order_by(EndUserStatement.created_at, EndUserStatement.id)
        for row in (await self.db.execute(stmt)).scalars():
            if row.licence_id is not None:
                out[row.licence_id].append(row)
        return out

    async def for_party(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[EndUserStatement]:
        stmt = select(EndUserStatement).where(EndUserStatement.party_id == party_id)
        if not include_archived:
            stmt = stmt.where(EndUserStatement.archived_at.is_(None))
        stmt = stmt.order_by(EndUserStatement.created_at, EndUserStatement.id)
        return list((await self.db.execute(stmt)).scalars())
