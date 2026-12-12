"""Data access for job work orders (#301, ADR 0414). Tenant-scoped by RLS (a record of another
workspace is not found) and entity-scoped by the session (ADR 0130). The list is keyset-paginated
newest first; a page's issues, receipts, lines, consumptions, bills and labels load in one query
per kind, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.models.buying import Lot, VendorBill
from app.models.entity import LegalEntity
from app.models.job_work import (
    JobWorkConsumption,
    JobWorkIssue,
    JobWorkOrder,
    JobWorkOrderBill,
    JobWorkReceipt,
    JobWorkReceiptLine,
)
from app.models.orders import SalesOrder
from app.models.party import Party
from app.models.product import Product
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


def _wanted(ids: Iterable[uuid.UUID | None]) -> set[uuid.UUID]:
    return {i for i in ids if i is not None}


class JobWorkRepository(BaseRepository[JobWorkOrder]):
    model = JobWorkOrder

    async def get_one(self, order_id: uuid.UUID, *, lock: bool = False) -> JobWorkOrder | None:
        stmt = select(JobWorkOrder).where(
            JobWorkOrder.id == order_id, JobWorkOrder.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        status: str | None,
        job_worker_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[JobWorkOrder], str | None]:
        stmt = select(JobWorkOrder).where(JobWorkOrder.archived_at.is_(None))
        if status is not None:
            stmt = stmt.where(JobWorkOrder.status == status)
        if job_worker_id is not None:
            stmt = stmt.where(JobWorkOrder.job_worker_id == job_worker_id)
        return await self.page(
            stmt,
            sort=[JobWorkOrder.created_at, JobWorkOrder.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def add_rows(self, rows: Sequence[object]) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    # ---------------------------------------------------------------- children

    async def issues_for(
        self, order_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[JobWorkIssue]]:
        ids = list(order_ids)
        out: dict[uuid.UUID, builtins.list[JobWorkIssue]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(JobWorkIssue)
            .where(JobWorkIssue.order_id.in_(ids))
            .order_by(JobWorkIssue.id)  # UUIDv7: the order they were recorded in
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.order_id].append(row)
        return out

    async def issue(self, issue_id: uuid.UUID) -> JobWorkIssue | None:
        return await self.db.get(JobWorkIssue, issue_id)

    async def settled(self, issue_id: uuid.UUID) -> Decimal:
        """How much of the issue receipts settled so far (consumed, scrapped or returned, plus the
        loss), in the issue's unit."""
        stmt = select(
            func.coalesce(
                func.sum(JobWorkConsumption.issue_quantity + JobWorkConsumption.issue_loss), 0
            )
        ).where(JobWorkConsumption.issue_id == issue_id)
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def receipts_for(
        self, order_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[JobWorkReceipt]]:
        ids = list(order_ids)
        out: dict[uuid.UUID, builtins.list[JobWorkReceipt]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(JobWorkReceipt)
            .where(JobWorkReceipt.order_id.in_(ids))
            .order_by(JobWorkReceipt.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.order_id].append(row)
        return out

    async def lines_for(
        self, order_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[JobWorkReceiptLine]]:
        """Receipt lines by receipt id, for these orders."""
        ids = list(order_ids)
        out: dict[uuid.UUID, builtins.list[JobWorkReceiptLine]] = {}
        if not ids:
            return out
        stmt = (
            select(JobWorkReceiptLine)
            .where(JobWorkReceiptLine.order_id.in_(ids))
            .order_by(JobWorkReceiptLine.receipt_id, JobWorkReceiptLine.line_no)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out.setdefault(row.receipt_id, []).append(row)
        return out

    async def consumptions_for(
        self, line_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[JobWorkConsumption]]:
        ids = list(line_ids)
        out: dict[uuid.UUID, builtins.list[JobWorkConsumption]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(JobWorkConsumption)
            .where(JobWorkConsumption.receipt_line_id.in_(ids))
            .order_by(JobWorkConsumption.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.receipt_line_id].append(row)
        return out

    # ---------------------------------------------------------------- bills

    async def bill_ids_for(
        self, order_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[uuid.UUID]]:
        ids = list(order_ids)
        out: dict[uuid.UUID, builtins.list[uuid.UUID]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(JobWorkOrderBill.order_id, JobWorkOrderBill.vendor_bill_id)
            .where(JobWorkOrderBill.order_id.in_(ids))
            .order_by(JobWorkOrderBill.id)
        )
        for order_id, bill_id in (await self.db.execute(stmt)).all():
            out[order_id].append(bill_id)
        return out

    async def bill_link(
        self, order_id: uuid.UUID, vendor_bill_id: uuid.UUID
    ) -> JobWorkOrderBill | None:
        stmt = select(JobWorkOrderBill).where(
            JobWorkOrderBill.order_id == order_id,
            JobWorkOrderBill.vendor_bill_id == vendor_bill_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def remove_bill_link(self, link_id: uuid.UUID) -> None:
        await self.db.execute(delete(JobWorkOrderBill).where(JobWorkOrderBill.id == link_id))

    async def vendor_bill(self, bill_id: uuid.UUID) -> VendorBill | None:
        stmt = select(VendorBill).where(VendorBill.id == bill_id, VendorBill.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def bills(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, VendorBill]:
        wanted = _wanted(ids)
        if not wanted:
            return {}
        stmt = select(VendorBill).where(VendorBill.id.in_(wanted))
        return {b.id: b for b in (await self.db.execute(stmt)).scalars()}

    # ---------------------------------------------------------------- master data and labels

    async def party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def product(self, product_id: uuid.UUID) -> Product | None:
        stmt = select(Product).where(Product.id == product_id, Product.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def sales_order(self, order_id: uuid.UUID) -> SalesOrder | None:
        stmt = select(SalesOrder).where(SalesOrder.id == order_id, SalesOrder.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def stocked(self, product_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """The products that have ever had a lot (the workspace keeps them in stock)."""
        wanted = _wanted(product_ids)
        if not wanted:
            return set()
        stmt = (
            select(Lot.product_id)
            .where(Lot.product_id.in_(wanted))
            .group_by(Lot.product_id)
            .execution_options(entity_scope=False)
        )
        return set((await self.db.execute(stmt)).scalars())

    async def party_names(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = _wanted(ids)
        if not wanted:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(wanted)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def product_names(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = _wanted(ids)
        if not wanted:
            return {}
        stmt = select(Product.id, Product.name).where(Product.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def sales_order_refs(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = _wanted(ids)
        if not wanted:
            return {}
        stmt = select(SalesOrder.id, SalesOrder.ref).where(SalesOrder.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def lot_refs(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = _wanted(ids)
        if not wanted:
            return {}
        stmt = (
            select(Lot.id, Lot.ref).where(Lot.id.in_(wanted)).execution_options(entity_scope=False)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def home_country(self, entity_id: uuid.UUID, tenant_id: uuid.UUID) -> str | None:
        """The entity's country (ADR 0130), else the workspace's."""
        country = (
            await self.db.execute(select(LegalEntity.country).where(LegalEntity.id == entity_id))
        ).scalar_one_or_none()
        if country:
            return str(country)
        tenant = await self.db.get(Tenant, tenant_id)
        return tenant.country if tenant is not None else None
