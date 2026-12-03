"""Data access for forward contracts (ADR 0373). Tenant-scoped by RLS; the list is keyset-paginated
newest booking first; a page of contracts loads its utilisations and rollovers in two queries."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from sqlalchemy import func, select

from app.models.fx_contract import FxContract, FxContractRollover, FxContractUtilisation
from app.models.party import Party
from app.repositories.base import BaseRepository


class FxContractRepository(BaseRepository[FxContract]):
    model = FxContract

    async def get_one(self, contract_id: uuid.UUID, *, lock: bool = False) -> FxContract | None:
        stmt = select(FxContract).where(FxContract.id == contract_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        base: str | None,
        maturity_before: date | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[FxContract], str | None]:
        stmt = select(FxContract)
        if not include_archived:
            stmt = stmt.where(FxContract.archived_at.is_(None))
        if statuses:
            stmt = stmt.where(FxContract.status.in_(statuses))
        if base is not None:
            stmt = stmt.where(FxContract.base == base)
        if maturity_before is not None:
            stmt = stmt.where(FxContract.maturity_date < maturity_before)
        return await self.page(
            stmt,
            sort=[FxContract.booked_on, FxContract.created_at, FxContract.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def utilisations(
        self, contract_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[FxContractUtilisation]]:
        out: dict[uuid.UUID, builtins.list[FxContractUtilisation]] = defaultdict(list)
        if not contract_ids:
            return out
        stmt = (
            select(FxContractUtilisation)
            .where(FxContractUtilisation.fx_contract_id.in_(contract_ids))
            .order_by(
                FxContractUtilisation.utilised_on,
                FxContractUtilisation.created_at,
                FxContractUtilisation.id,
            )
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.fx_contract_id].append(row)
        return out

    async def rollovers(
        self, contract_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[FxContractRollover]]:
        out: dict[uuid.UUID, builtins.list[FxContractRollover]] = defaultdict(list)
        if not contract_ids:
            return out
        stmt = (
            select(FxContractRollover)
            .where(FxContractRollover.fx_contract_id.in_(contract_ids))
            .order_by(
                FxContractRollover.rolled_on, FxContractRollover.created_at, FxContractRollover.id
            )
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.fx_contract_id].append(row)
        return out

    async def utilisation_count(self, contract_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(FxContractUtilisation.fx_contract_id == contract_id)
        return int((await self.db.execute(stmt)).scalar_one())

    async def live_party(self, party_id: uuid.UUID) -> bool:
        """The bank as a party: it must exist in this workspace and not be archived."""
        stmt = select(Party.id).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None
