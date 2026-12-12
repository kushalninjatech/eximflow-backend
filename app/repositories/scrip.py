"""Data access for duty-credit scrips (ADR 0377). Tenant-scoped by RLS; the list is keyset-paginated
soonest expiry first; a page of scrips loads its movements, claim links and credited totals in
three queries."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, case, func, literal, select, tuple_

from app.core.constants import TimerStatus
from app.core.exceptions import BadRequestError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.payment_constants import IncentiveStatus
from app.db.entities import EntityForbiddenError, entity_scope
from app.models.customs import CustomsDeclaration
from app.models.outbox import Timer
from app.models.party import Party
from app.models.payments import IncentiveClaim, PaymentReceived
from app.models.scrip import (
    Scrip,
    ScripIncentiveLink,
    ScripMovement,
    ScripMovementKind,
    ScripSaleReceipt,
    ScripStatus,
)
from app.repositories.base import BaseRepository

# A sale with no due date sorts after every dated one.
_NO_DUE_DATE = date(9999, 12, 31)
_TRANSFER = ScripMovementKind.TRANSFER.value


@dataclass(frozen=True)
class ScripTotalsRow:
    """Per programme + currency: what the scrips counted add up to."""

    programme_code: str
    currency: str
    scrip_count: int
    issued: Decimal
    used: Decimal
    sold: Decimal
    lapsed: Decimal
    balance: Decimal


@dataclass(frozen=True)
class SaleTotalsRow:
    """Per programme + currency: the live transfers (sales) of the counted scrips."""

    programme_code: str
    currency: str
    sales_count: int
    sale_amount: Decimal
    sale_price: Decimal
    outstanding: Decimal
    open_sales_count: int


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

    # ---------------------------------------------------------------- sale receipts (#868)

    async def receipts(
        self, scrip_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ScripSaleReceipt]]:
        """Every receipt (reversed ones included) keyed by movement id, in the order recorded;
        one query for any number of scrips."""
        out: dict[uuid.UUID, builtins.list[ScripSaleReceipt]] = defaultdict(list)
        if not scrip_ids:
            return out
        stmt = (
            select(ScripSaleReceipt)
            .where(ScripSaleReceipt.scrip_id.in_(scrip_ids))
            .order_by(ScripSaleReceipt.created_at, ScripSaleReceipt.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.movement_id].append(row)
        return out

    async def receipt(
        self, movement_id: uuid.UUID, receipt_id: uuid.UUID, *, lock: bool = False
    ) -> ScripSaleReceipt | None:
        stmt = select(ScripSaleReceipt).where(
            ScripSaleReceipt.id == receipt_id, ScripSaleReceipt.movement_id == movement_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_receipt(self, receipt: ScripSaleReceipt) -> ScripSaleReceipt:
        self.db.add(receipt)
        await self.db.flush()
        return receipt

    async def payment(self, payment_id: uuid.UUID, *, lock: bool = False) -> PaymentReceived | None:
        """A bank receipt of the workspace (RLS). One of an entity the member can't work in is
        answered with 403 `entity_forbidden` (not 'not found'): the member named it."""
        stmt = (
            select(PaymentReceived)
            .where(PaymentReceived.id == payment_id)
            .execution_options(entity_scope=False)
        )
        if lock:
            stmt = stmt.with_for_update()
        found = (await self.db.execute(stmt)).scalar_one_or_none()
        scope = entity_scope(self.db.sync_session)
        if found is not None and scope is not None and found.entity_id not in scope:
            raise EntityForbiddenError(found.entity_id)
        return found

    async def party_exists(self, party_id: uuid.UUID) -> bool:
        stmt = select(Party.id).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).first() is not None

    # ---------------------------------------------------------------- sales list and report

    async def sales(
        self,
        *,
        statuses: Sequence[str],
        buyer_party_id: uuid.UUID | None,
        due_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[tuple[ScripMovement, Scrip]], str | None]:
        """Live transfers of live scrips, due soonest first (undated last), then by sale date;
        keyset-paged on (due date or 9999-12-31, sale date, movement id)."""
        due = func.coalesce(ScripMovement.payment_due_on, literal(_NO_DUE_DATE, Date))
        stmt = (
            select(ScripMovement, Scrip)
            .join(Scrip, Scrip.id == ScripMovement.scrip_id)
            .where(
                Scrip.archived_at.is_(None),
                ScripMovement.kind == _TRANSFER,
                ScripMovement.reversed_at.is_(None),
                ScripMovement.payment_status.in_(statuses),
            )
        )
        if buyer_party_id is not None:
            stmt = stmt.where(ScripMovement.buyer_party_id == buyer_party_id)
        if due_before is not None:
            stmt = stmt.where(ScripMovement.payment_due_on < due_before)
        if cursor is not None:
            after = decode_cursor(cursor, arity=3)
            if not (
                isinstance(after[0], date)
                and isinstance(after[1], date)
                and isinstance(after[2], uuid.UUID)
            ):
                raise BadRequestError("This page link is no longer valid. Reload the list.")
            stmt = stmt.where(tuple_(due, ScripMovement.on, ScripMovement.id) > tuple_(*after))
        size = clamp_limit(limit)
        rows = (
            await self.db.execute(
                stmt.order_by(due, ScripMovement.on, ScripMovement.id).limit(size + 1)
            )
        ).all()
        pairs = [(m, s) for m, s in rows]
        if len(pairs) <= size:
            return pairs, None
        pairs = pairs[:size]
        last = pairs[-1][0]
        return pairs, encode_cursor((last.payment_due_on or _NO_DUE_DATE, last.on, last.id))

    @staticmethod
    def _counted(
        stmt: Any, *, issued_from: date | None, issued_to: date | None, programme_code: str | None
    ) -> Any:
        stmt = stmt.where(Scrip.archived_at.is_(None))
        if issued_from is not None:
            stmt = stmt.where(Scrip.issued_on >= issued_from)
        if issued_to is not None:
            stmt = stmt.where(Scrip.issued_on <= issued_to)
        if programme_code is not None:
            stmt = stmt.where(Scrip.programme_code == programme_code)
        return stmt

    async def summary_rows(
        self,
        *,
        issued_from: date | None,
        issued_to: date | None,
        programme_code: str | None,
    ) -> tuple[
        builtins.list[ScripTotalsRow], builtins.list[SaleTotalsRow], dict[tuple[str, str], Decimal]
    ]:
        """The register report's sums: one aggregate query over the scrips, one over their live
        transfers and one over their live receipts (never one per scrip)."""
        group = (Scrip.programme_code, Scrip.currency)
        is_expired = Scrip.status == ScripStatus.EXPIRED.value
        is_open = Scrip.status.in_([ScripStatus.ACTIVE.value, ScripStatus.PARTLY_USED.value])
        scrips = self._counted(
            select(
                *group,
                func.count(Scrip.id),
                func.sum(Scrip.face_value),
                func.sum(Scrip.utilised_amount),
                func.sum(Scrip.transferred_amount),
                func.coalesce(func.sum(case((is_expired, Scrip.balance_amount), else_=0)), 0),
                func.coalesce(func.sum(case((is_open, Scrip.balance_amount), else_=0)), 0),
            ),
            issued_from=issued_from,
            issued_to=issued_to,
            programme_code=programme_code,
        ).group_by(*group)
        totals = [
            ScripTotalsRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7])
            for r in (await self.db.execute(scrips)).all()
        ]
        tracked = ScripMovement.payment_status != "not_tracked"
        open_ = ScripMovement.payment_status.in_(["unpaid", "part_paid"])
        sales = (
            self._counted(
                select(
                    *group,
                    func.count(ScripMovement.id),
                    func.sum(ScripMovement.amount),
                    func.sum(ScripMovement.price),
                    func.coalesce(
                        func.sum(
                            case(
                                (tracked, ScripMovement.price - ScripMovement.received_amount),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(func.sum(case((open_, 1), else_=0)), 0),
                ).join(ScripMovement, ScripMovement.scrip_id == Scrip.id),
                issued_from=issued_from,
                issued_to=issued_to,
                programme_code=programme_code,
            )
            .where(ScripMovement.kind == _TRANSFER, ScripMovement.reversed_at.is_(None))
            .group_by(*group)
        )
        sale_rows = [
            SaleTotalsRow(r[0], r[1], r[2], r[3], r[4], r[5], int(r[6]))
            for r in (await self.db.execute(sales)).all()
        ]
        received_stmt = (
            self._counted(
                select(*group, func.sum(ScripSaleReceipt.amount)).join(
                    ScripSaleReceipt, ScripSaleReceipt.scrip_id == Scrip.id
                ),
                issued_from=issued_from,
                issued_to=issued_to,
                programme_code=programme_code,
            )
            .where(ScripSaleReceipt.reversed_at.is_(None))
            .group_by(*group)
        )
        received = {(r[0], r[1]): r[2] for r in (await self.db.execute(received_stmt)).all()}
        return totals, sale_rows, received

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

    # --- #910 scrip-sale uses of a bank receipt
    async def receipts_for_payment(
        self, payment_id: uuid.UUID
    ) -> builtins.list[tuple[ScripSaleReceipt, ScripMovement, Scrip]]:
        """A bank receipt's scrip-sale receipts with their sale and scrip, reversed ones
        included, ordered received_on, created_at, id. One query."""
        stmt = (
            select(ScripSaleReceipt, ScripMovement, Scrip)
            .join(ScripMovement, ScripMovement.id == ScripSaleReceipt.movement_id)
            .join(Scrip, Scrip.id == ScripSaleReceipt.scrip_id)
            .where(ScripSaleReceipt.payment_id == payment_id)
            .order_by(
                ScripSaleReceipt.received_on,
                ScripSaleReceipt.created_at,
                ScripSaleReceipt.id,
            )
        )
        return [(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()]
