"""Data access for export controls (ADR 0284): classifications, licences, drawdowns and end-user
statements. Tenant-scoped by RLS; lists are keyset-paginated; a page of licences loads its
drawdowns and statements in one query each (no N+1)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, Select, column, exists, false, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import QueryableAttribute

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


def _like(q: str) -> str:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _in_array(
    array: QueryableAttribute[list[dict[str, Any]]], key: str, pattern: str
) -> ColumnElement[bool]:
    """Any element of the JSONB array has `key` matching `pattern` (ILIKE, `\\` escapes)."""
    element = func.jsonb_array_elements(array).table_valued(column("value", JSONB)).alias("e")
    return exists(
        select(literal(1))
        .select_from(element)
        .where(element.c.value[key].astext.ilike(pattern, escape="\\"))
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
        entity_ids: Collection[uuid.UUID] | None = None,
        q: str | None = None,
    ) -> tuple[builtins.list[ExportLicence], str | None]:
        """A page of licences, newest first. `entity_ids`: only these entities' (a member's
        scope; empty finds nothing). `q`: case-insensitive, `%` and `_` literal, in the number,
        authority, general licence name, an end user's name or an item's code (what
        `licence_service.matches` checks in Python)."""
        stmt: Select[ExportLicence] = select(ExportLicence)
        if not include_archived:
            stmt = stmt.where(ExportLicence.archived_at.is_(None))
        if entity_id is not None:
            stmt = stmt.where(ExportLicence.entity_id == entity_id)
        if entity_ids is not None:
            ids = sorted(set(entity_ids))
            stmt = stmt.where(ExportLicence.entity_id.in_(ids) if ids else false())
        if q is not None and q.strip():
            pattern = _like(q)
            stmt = stmt.where(
                or_(
                    ExportLicence.number.ilike(pattern, escape="\\"),
                    ExportLicence.authority.ilike(pattern, escape="\\"),
                    ExportLicence.general_name.ilike(pattern, escape="\\"),
                    _in_array(ExportLicence.end_users, "name", pattern),
                    _in_array(ExportLicence.items, "code", pattern),
                )
            )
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

    # --- #510 drawdowns by hand
    async def get_for_licence(
        self, licence_id: uuid.UUID, drawdown_id: uuid.UUID, *, lock: bool = False
    ) -> ExportLicenceDrawdown | None:
        """The licence's drawdown (None when missing or another licence's)."""
        stmt = select(ExportLicenceDrawdown).where(
            ExportLicenceDrawdown.id == drawdown_id,
            ExportLicenceDrawdown.licence_id == licence_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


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
