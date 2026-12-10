"""AI credits (ADR 0702): the rate card (global, read-only), the workspace's account and its
append-only ledger. RLS scopes the tenant tables to the session's tenant."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.ai_credits import LOW_RATIO, CreditEntryKind, CreditState, credit_state
from app.core.ai_usage import Meter
from app.core.ids import new_id
from app.models.ai_credits import AICreditAccount, AICreditEntry, AICreditRate


class AICreditRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------ the account

    async def account(self, *, lock: bool = False) -> AICreditAccount | None:
        """The workspace's account (none: not on credits). `lock` holds the row until commit;
        every balance change takes it, after any usage-key lock."""
        stmt = select(AICreditAccount).limit(1)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_account(self, row: AICreditAccount) -> AICreditAccount:
        """Open the workspace's account (one per workspace): a concurrent opener's row wins and
        is returned, locked until commit."""
        await self.db.execute(
            insert(AICreditAccount)
            .values(
                id=row.id or new_id(),
                tenant_id=row.tenant_id,
                balance=row.balance if row.balance is not None else Decimal(0),
                cycle_started_at=row.cycle_started_at,
                cycle_credited=row.cycle_credited if row.cycle_credited is not None else Decimal(0),
                version=1,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id"])
        )
        opened = await self.account(lock=True)
        assert opened is not None  # just inserted, or a concurrent opener's (same tenant, RLS)
        return opened

    async def exhausted(self) -> bool:
        """On credits and nothing left (one indexed read; #709 pauses AI on it)."""
        balance = await self.db.scalar(select(AICreditAccount.balance).limit(1))
        return balance is not None and balance <= 0

    async def cycle_usage(self, since: datetime) -> Decimal:
        """Credits AI usage spent since `since` (the cycle start), charged plus unfunded: what the
        runaway cap is compared with (#709, ADR 0760 §5). One indexed sum."""
        total = await self.db.scalar(
            select(func.coalesce(func.sum(AICreditEntry.unfunded - AICreditEntry.amount), 0)).where(
                AICreditEntry.kind == CreditEntryKind.USAGE.value,
                AICreditEntry.created_at >= since,
            )
        )
        return Decimal(total or 0)

    async def state(
        self, low_ratio: Decimal = LOW_RATIO
    ) -> tuple[CreditState, AICreditAccount | None]:
        """`low_ratio`: the workspace's effective low line (`load_effective_policy`, #741)."""
        row = await self.account()
        if row is None:
            return CreditState.NOT_METERED, None
        return credit_state(row.balance, row.cycle_credited, low_ratio), row

    # ------------------------------------------------------------ the rate card

    async def rate_at(self, meter: Meter, at: datetime) -> Decimal | None:
        """The rate in force at `at`: the latest row with `effective_from <= at`."""
        stmt = (
            select(AICreditRate.credits_per_unit)
            .where(AICreditRate.meter == meter.value, AICreditRate.effective_from <= at)
            .order_by(AICreditRate.effective_from.desc())
            .limit(1)
        )
        return await self.db.scalar(stmt)

    async def rates_current(self, at: datetime | None = None) -> dict[Meter, AICreditRate]:
        """The rate in force now (or at `at`) for every meter that has one."""
        stmt = (
            select(AICreditRate)
            .where(AICreditRate.effective_from <= (at or clock.now()))
            .order_by(AICreditRate.meter, AICreditRate.effective_from.desc())
        )
        current: dict[Meter, AICreditRate] = {}
        for row in (await self.db.execute(stmt)).scalars():
            meter = Meter(row.meter)
            current.setdefault(meter, row)
        return current

    # ------------------------------------------------------------ the ledger

    async def entry_by_key(self, source_key: str) -> AICreditEntry | None:
        stmt = select(AICreditEntry).where(AICreditEntry.source_key == source_key).limit(1)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_entry(self, row: AICreditEntry) -> AICreditEntry:
        self.db.add(row)
        await self.db.flush()
        return row

    async def flush(self) -> None:
        await self.db.flush()
