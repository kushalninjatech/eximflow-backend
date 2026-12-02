"""Check rules, check runs and discrepancies (tenant-scoped)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select

from app.models.check import CheckRule, CheckRun, Discrepancy
from app.models.document import Document
from app.repositories.base import BaseRepository


class CheckRuleRepository(BaseRepository[CheckRule]):
    model = CheckRule

    async def all_rules(self) -> list[CheckRule]:
        stmt = select(CheckRule).order_by(CheckRule.rule_key, CheckRule.id)
        return list((await self.db.execute(stmt)).scalars())

    async def count(self) -> int:
        stmt = select(func.count()).select_from(CheckRule)
        return int((await self.db.execute(stmt)).scalar_one())

    async def keys(self) -> set[str]:
        return set((await self.db.execute(select(CheckRule.rule_key))).scalars())

    async def get_by_key(self, rule_key: str) -> CheckRule | None:
        stmt = select(CheckRule).where(CheckRule.rule_key == rule_key)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class CheckRunRepository(BaseRepository[CheckRun]):
    model = CheckRun

    async def latest_for_shipment(self, shipment_id: uuid.UUID) -> CheckRun | None:
        stmt = (
            select(CheckRun)
            .where(CheckRun.shipment_id == shipment_id)
            .order_by(CheckRun.started_at.desc(), CheckRun.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class DiscrepancyRepository(BaseRepository[Discrepancy]):
    model = Discrepancy

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, lock: bool = False
    ) -> list[Discrepancy]:
        stmt = select(Discrepancy).where(Discrepancy.shipment_id == shipment_id)
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt.order_by(Discrepancy.id))).scalars())

    async def existing_documents(self, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        """Which of these document ids exist in this workspace (findings link only to those)."""
        if not ids:
            return set()
        stmt = select(Document.id).where(Document.id.in_(list(ids)))
        return set((await self.db.execute(stmt)).scalars())

    async def for_run(self, run_id: uuid.UUID) -> list[Discrepancy]:
        stmt = select(Discrepancy).where(Discrepancy.last_check_run_id == run_id)
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        shipment_id: uuid.UUID | None,
        statuses: Sequence[str],
        severity: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[Discrepancy], str | None]:
        stmt = select(Discrepancy)
        if shipment_id is not None:
            stmt = stmt.where(Discrepancy.shipment_id == shipment_id)
        if statuses:
            stmt = stmt.where(Discrepancy.status.in_(statuses))
        if severity:
            stmt = stmt.where(Discrepancy.severity == severity)
        return await self.page(
            stmt,
            sort=[Discrepancy.created_at, Discrepancy.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )
