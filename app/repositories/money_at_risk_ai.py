"""Money at risk, AI layer (#671, ADR 0701): the ranking columns of `money_at_risk_items`, the
suggested recipient of each item, and the party and contacts a drafted follow-up goes to.

The AI columns are bookkeeping, not a change to the item: writes leave `updated_at` as it was, so
the snapshot's own change tracking is not disturbed. Every read is one statement per record type.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import bindparam, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fx_contract import FxContract
from app.models.money_at_risk import MoneyAtRiskItem
from app.models.party import Contact, Party
from app.models.payments import IncentiveClaim, Invoice, RealisationRecord


@dataclass(frozen=True)
class AIFields:
    rank: int
    explanation: str | None


@dataclass(frozen=True)
class AIRanking:
    """The latest stored ranking of the open items."""

    run_id: uuid.UUID
    ranked_at: datetime
    items_ranked: int


@dataclass(frozen=True)
class RankedRow:
    key: str
    rank: int
    explanation: str


class MoneyAtRiskAIRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ---------------------------------------------------------------- ranking columns

    async def clear(self) -> int:
        """Null the AI columns of every row that has any (a new ranking replaces the old one; a
        refused or skipped one leaves none, never a stale order)."""
        row = MoneyAtRiskItem
        result = await self.db.execute(
            update(row)
            .where(
                row.ai_rank.is_not(None)
                | row.ai_explanation.is_not(None)
                | row.ai_run_id.is_not(None)
                | row.ai_ranked_at.is_not(None)
            )
            .values(
                ai_rank=None,
                ai_explanation=None,
                ai_run_id=None,
                ai_ranked_at=None,
                updated_at=row.updated_at,
            )
            .returning(row.id)
        )
        return len(result.all())

    async def store(
        self,
        tenant_id: uuid.UUID,
        ranked: Sequence[RankedRow],
        *,
        run_id: uuid.UUID,
        ranked_at: datetime,
    ) -> int:
        """Write the ranks of open rows by key (one statement, executed for every row)."""
        if not ranked:
            return 0
        row = MoneyAtRiskItem
        stmt = (
            update(row)
            .where(
                row.tenant_id == tenant_id,
                row.item_key == bindparam("b_key"),
                row.resolution.is_(None),
            )
            .values(
                ai_rank=bindparam("b_rank"),
                ai_explanation=bindparam("b_explanation"),
                ai_run_id=run_id,
                ai_ranked_at=ranked_at,
                updated_at=row.updated_at,
            )
        )
        # Core executemany on the session's connection (ORM bulk UPDATE matches by primary key).
        conn = await self.db.connection()
        await conn.execute(
            stmt,
            [{"b_key": r.key, "b_rank": r.rank, "b_explanation": r.explanation} for r in ranked],
        )
        # asyncpg reports no row count for an executemany: count what was stored.
        stored = await self.db.scalar(
            select(func.count(MoneyAtRiskItem.id)).where(MoneyAtRiskItem.ai_run_id == run_id)
        )
        return int(stored or 0)

    async def fields(self) -> dict[str, AIFields]:
        """The stored rank and sentence of every ranked open row (at most `AI_RANK_MAX`)."""
        stmt = select(
            MoneyAtRiskItem.item_key, MoneyAtRiskItem.ai_rank, MoneyAtRiskItem.ai_explanation
        ).where(MoneyAtRiskItem.ai_rank.is_not(None), MoneyAtRiskItem.resolution.is_(None))
        return {
            r[0]: AIFields(int(r[1]), r[2])
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None
        }

    async def ranking(self, visible_keys: Collection[str]) -> AIRanking | None:
        """The latest ranking as the caller sees it: `items_ranked` counts only the ranked rows
        among `visible_keys` (the caller's own items, entity scope applied); None when none."""
        if not visible_keys:
            return None
        stmt = (
            select(
                MoneyAtRiskItem.ai_run_id,
                MoneyAtRiskItem.ai_ranked_at,
                func.count(MoneyAtRiskItem.id),
            )
            .where(
                MoneyAtRiskItem.ai_rank.is_not(None),
                MoneyAtRiskItem.ai_run_id.is_not(None),
                MoneyAtRiskItem.ai_ranked_at.is_not(None),
                MoneyAtRiskItem.item_key.in_(list(visible_keys)),
            )
            .group_by(MoneyAtRiskItem.ai_run_id, MoneyAtRiskItem.ai_ranked_at)
            .order_by(MoneyAtRiskItem.ai_ranked_at.desc())
            .limit(1)
        )
        found = (await self.db.execute(stmt)).first()
        if found is None or found[0] is None or found[1] is None:
            return None
        return AIRanking(found[0], found[1], int(found[2]))

    # ---------------------------------------------------------------- suggested recipient

    async def claim_brokers(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not ids:
            return {}
        stmt = select(IncentiveClaim.id, IncentiveClaim.broker_party_id).where(
            IncentiveClaim.id.in_(list(ids)), IncentiveClaim.broker_party_id.is_not(None)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all() if r[1] is not None}

    async def forward_banks(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not ids:
            return {}
        stmt = select(FxContract.id, FxContract.bank_party_id).where(
            FxContract.id.in_(list(ids)), FxContract.bank_party_id.is_not(None)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all() if r[1] is not None}

    async def invoice_customers(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not ids:
            return {}
        stmt = select(Invoice.id, Invoice.customer_id).where(Invoice.id.in_(list(ids)))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def realisation_customers(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """The customer of the invoice a realisation record is for."""
        if not ids:
            return {}
        stmt = (
            select(RealisationRecord.id, Invoice.customer_id)
            .join(Invoice, Invoice.id == RealisationRecord.invoice_id)
            .where(RealisationRecord.id.in_(list(ids)))
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    # ---------------------------------------------------------------- recipient of a draft

    async def live_party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalars().first()

    async def contacts(self, party_id: uuid.UUID) -> builtins.list[Contact]:
        """Live contacts, primary first."""
        stmt = (
            select(Contact)
            .where(Contact.party_id == party_id, Contact.archived_at.is_(None))
            .order_by(Contact.is_primary.desc(), Contact.name, Contact.id)
        )
        return list((await self.db.execute(stmt)).scalars())
