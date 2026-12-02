"""Samples and their lines (ADR 0137), tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orders import Quotation, Requirement
from app.models.sample import Sample, SampleLine
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SampleFilters:
    status: str | None = None
    customer_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
    q: str | None = None
    include_archived: bool = False


class SampleRepository(BaseRepository[Sample]):
    model = Sample

    async def locked(self, sample_id: uuid.UUID) -> Sample | None:
        stmt = (
            select(Sample)
            .where(Sample.id == sample_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: SampleFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Sample], str | None]:
        stmt = select(Sample)
        if not filters.include_archived:
            stmt = stmt.where(Sample.archived_at.is_(None))
        if filters.status:
            stmt = stmt.where(Sample.status == filters.status)
        if filters.customer_id is not None:
            stmt = stmt.where(Sample.customer_id == filters.customer_id)
        if filters.requirement_id is not None:
            stmt = stmt.where(Sample.requirement_id == filters.requirement_id)
        if filters.q:
            like = f"%{filters.q.strip()}%"
            stmt = stmt.where(Sample.ref.ilike(like) | Sample.tracking_number.ilike(like))
        return await self.page(
            stmt, sort=[Sample.created_at, Sample.id], cursor=cursor, limit=limit, descending=True
        )


class SampleLineRepository(BaseRepository[SampleLine]):
    model = SampleLine

    async def for_samples(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[SampleLine]]:
        out: dict[uuid.UUID, builtins.list[SampleLine]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(SampleLine)
            .where(SampleLine.sample_id.in_(list(set(ids))))
            .order_by(SampleLine.sample_id, SampleLine.line_no)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.sample_id].append(row)
        return out

    async def replace(self, sample_id: uuid.UUID, rows: Sequence[SampleLine]) -> None:
        await self.db.execute(delete(SampleLine).where(SampleLine.sample_id == sample_id))
        self.db.add_all(rows)
        await self.db.flush()


class SampleLookupRepository:
    """What samples read from other modules."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def requirement_customer(
        self, requirement_id: uuid.UUID
    ) -> tuple[bool, uuid.UUID | None]:
        """(exists and is live, its customer)."""
        stmt = select(Requirement.customer_id).where(
            Requirement.id == requirement_id, Requirement.archived_at.is_(None)
        )
        row = (await self.db.execute(stmt)).first()
        return (row is not None, row[0] if row is not None else None)

    async def quotation_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(Quotation.id, Quotation.ref, Quotation.revision).where(
            Quotation.id.in_(unique)
        )
        return {
            r[0]: r[1] if r[2] <= 1 else f"{r[1]} r{r[2]}"
            for r in (await self.db.execute(stmt)).all()
        }

    async def tenant_timezone(self, tenant_id: uuid.UUID) -> str | None:
        stmt = select(Tenant.timezone).where(Tenant.id == tenant_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()
