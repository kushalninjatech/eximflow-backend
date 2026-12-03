"""Data access for duty-credit scrips (ADR 0377). Tenant-scoped by RLS; the list is keyset-paginated
soonest expiry first; a page of scrips loads its movements, claim links and credited totals in
three queries."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.constants import TimerStatus
from app.core.payment_constants import IncentiveStatus
from app.models.customs import CustomsDeclaration
from app.models.outbox import Timer
from app.models.payments import IncentiveClaim
from app.models.scrip import Scrip, ScripIncentiveLink, ScripMovement
from app.repositories.base import BaseRepository


class ScripRepository(BaseRepository[Scrip]):
    model = Scrip

    async def get_one(self, scrip_id: uuid.UUID, *, lock: bool = False) -> Scrip | None:
        """A live scrip (archived ones are gone for the API)."""
        stmt = select(Scrip).where(Scrip.id == scrip_id, Scrip.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def number_taken(self, programme_code: str, number: str) -> bool:
        stmt = select(Scrip.id).where(
            Scrip.programme_code == programme_code,
            Scrip.number == number,
            Scrip.archived_at.is_(None),
        )
        return (await self.db.execute(stmt)).first() is not None

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        programme_code: str | None,
        expiring_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Scrip], str | None]:
        stmt = select(Scrip).where(Scrip.archived_at.is_(None))
        if statuses:
            stmt = stmt.where(Scrip.status.in_(statuses))
        if programme_code is not None:
            stmt = stmt.where(Scrip.programme_code == programme_code)
        if expiring_before is not None:
            stmt = stmt.where(Scrip.expires_on < expiring_before)
        return await self.page(
            stmt,
            sort=[Scrip.expires_on, Scrip.created_at, Scrip.id],
            cursor=cursor,
            limit=limit,
        )

    # ---------------------------------------------------------------- movements

    async def add_movement(self, movement: ScripMovement) -> ScripMovement:
        self.db.add(movement)
        await self.db.flush()
        return movement

    async def movement(
        self, scrip_id: uuid.UUID, movement_id: uuid.UUID, *, lock: bool = False
    ) -> ScripMovement | None:
        stmt = select(ScripMovement).where(
            ScripMovement.id == movement_id, ScripMovement.scrip_id == scrip_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def movements(
        self, scrip_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ScripMovement]]:
        """Every movement, reversed ones included, in the order they were recorded."""
        out: dict[uuid.UUID, builtins.list[ScripMovement]] = defaultdict(list)
        if not scrip_ids:
            return out
        stmt = (
            select(ScripMovement)
            .where(ScripMovement.scrip_id.in_(scrip_ids))
            .order_by(ScripMovement.created_at, ScripMovement.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.scrip_id].append(row)
        return out

    # ---------------------------------------------------------------- claims

    async def claims(self, claim_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, IncentiveClaim]:
        if not claim_ids:
            return {}
        stmt = select(IncentiveClaim).where(IncentiveClaim.id.in_(claim_ids))
        return {c.id: c for c in (await self.db.execute(stmt)).scalars()}

    async def link(
        self, tenant_id: uuid.UUID, scrip_id: uuid.UUID, claim_ids: Sequence[uuid.UUID]
    ) -> None:
        for claim_id in claim_ids:
            self.db.add(
                ScripIncentiveLink(tenant_id=tenant_id, scrip_id=scrip_id, incentive_id=claim_id)
            )
        await self.db.flush()

    async def links(
        self, scrip_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[tuple[uuid.UUID, Decimal | None]]]:
        """Per scrip: (claim id, the amount credited on it when it is still credited)."""
        out: dict[uuid.UUID, builtins.list[tuple[uuid.UUID, Decimal | None]]] = defaultdict(list)
        if not scrip_ids:
            return out
        credited = (IncentiveClaim.status == IncentiveStatus.RECEIVED.value) & (
            IncentiveClaim.currency == Scrip.currency
        )
        stmt = (
            select(
                ScripIncentiveLink.scrip_id,
                ScripIncentiveLink.incentive_id,
                IncentiveClaim.received_amount,
                credited,
            )
            .join(IncentiveClaim, IncentiveClaim.id == ScripIncentiveLink.incentive_id)
            .join(Scrip, Scrip.id == ScripIncentiveLink.scrip_id)
            .where(ScripIncentiveLink.scrip_id.in_(scrip_ids))
            .order_by(ScripIncentiveLink.scrip_id, IncentiveClaim.created_at, IncentiveClaim.id)
        )
        for scrip_id, claim_id, amount, is_credited in (await self.db.execute(stmt)).all():
            out[scrip_id].append((claim_id, amount if is_credited else None))
        return out

    async def customs_declaration_exists(self, declaration_id: uuid.UUID) -> bool:
        stmt = select(CustomsDeclaration.id).where(CustomsDeclaration.id == declaration_id)
        return (await self.db.execute(stmt)).first() is not None

    # ---------------------------------------------------------------- timers

    async def rearm_timer(
        self, dedupe_key: str, *, due_at: datetime, payload: dict[str, Any]
    ) -> bool:
        """A fired or cancelled expiry timer back to pending for a new expiry date (an
        authority extended the scrip): the reminder belongs to the date, not to the scrip.
        False when there is no such timer."""
        stmt = select(Timer).where(Timer.dedupe_key == dedupe_key).with_for_update()
        timer = (await self.db.execute(stmt)).scalar_one_or_none()
        if timer is None:
            return False
        timer.status = TimerStatus.PENDING.value
        timer.due_at = due_at
        timer.payload = payload
        timer.fired_at = None
        timer.attempts = 0
        timer.last_error = None
        await self.db.flush()
        return True

    async def cancel_timer(self, dedupe_key: str) -> bool:
        """Cancel the pending timer with this key (its date is already past)."""
        stmt = select(Timer).where(
            Timer.dedupe_key == dedupe_key, Timer.status == TimerStatus.PENDING.value
        )
        timer = (await self.db.execute(stmt)).scalar_one_or_none()
        if timer is None:
            return False
        timer.status = TimerStatus.CANCELLED.value
        await self.db.flush()
        return True
