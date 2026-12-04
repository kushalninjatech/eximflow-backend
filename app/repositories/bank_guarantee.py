"""Data access for bank guarantees and their events (#284). Tenant-scoped by RLS and entity-scoped
by the session (a member limited to some legal entities sees only those guarantees). A page of
guarantees loads its events, party names and linked-record references in one query per kind."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from sqlalchemy import or_, select

from app.core.money_constants import LIVE_GUARANTEE_STATUSES
from app.models.audit import DomainEvent
from app.models.bank_guarantee import BankGuarantee, BankGuaranteeEvent
from app.models.customs import CustomsDeclaration
from app.models.letter_of_credit import LetterOfCredit
from app.models.orders import PurchaseOrder, SalesOrder
from app.repositories.base import BaseRepository

_LIVE = [s.value for s in LIVE_GUARANTEE_STATUSES]


class BankGuaranteeRepository(BaseRepository[BankGuarantee]):
    model = BankGuarantee

    async def get_one(self, guarantee_id: uuid.UUID, *, lock: bool = False) -> BankGuarantee | None:
        stmt = select(BankGuarantee).where(
            BankGuarantee.id == guarantee_id, BankGuarantee.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        direction: str | None,
        status: str | None,
        expiring_on_or_before: date | None,
        today: date,
        linked_record: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[BankGuarantee], str | None]:
        stmt = select(BankGuarantee).where(BankGuarantee.archived_at.is_(None))
        if direction is not None:
            stmt = stmt.where(BankGuarantee.direction == direction)
        if status is not None:
            stmt = stmt.where(BankGuarantee.status == status)
        if expiring_on_or_before is not None:
            # Guarantees still in force whose expiry date falls in [today, that day].
            stmt = stmt.where(
                BankGuarantee.status.in_(_LIVE),
                BankGuarantee.expiry_date >= today,
                BankGuarantee.expiry_date <= expiring_on_or_before,
            )
        if linked_record is not None:
            stmt = stmt.where(
                or_(
                    BankGuarantee.sales_order_id == linked_record,
                    BankGuarantee.purchase_order_id == linked_record,
                    BankGuarantee.lc_id == linked_record,
                    BankGuarantee.customs_declaration_id == linked_record,
                )
            )
        return await self.page(
            stmt,
            sort=[BankGuarantee.created_at, BankGuarantee.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- events

    async def add_event(self, event: BankGuaranteeEvent) -> BankGuaranteeEvent:
        self.db.add(event)
        await self.db.flush()
        return event

    async def events(
        self, guarantee_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[BankGuaranteeEvent]]:
        """Every event, oldest first."""
        out: dict[uuid.UUID, builtins.list[BankGuaranteeEvent]] = defaultdict(list)
        if not guarantee_ids:
            return out
        stmt = (
            select(BankGuaranteeEvent)
            .where(BankGuaranteeEvent.guarantee_id.in_(guarantee_ids))
            .order_by(BankGuaranteeEvent.created_at, BankGuaranteeEvent.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.guarantee_id].append(row)
        return out

    async def deadline_recorded(self, guarantee_id: uuid.UUID, key: str) -> bool:
        """Whether the deadline alert with this key was already raised (a re-delivered timer)."""
        stmt = (
            select(DomainEvent.id)
            .where(
                DomainEvent.subject_id == guarantee_id,
                DomainEvent.type == "bank_guarantee.deadline",
                DomainEvent.payload["key"].as_string() == key,
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    # ---------------------------------------------------------------- linked records

    async def sales_orders(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(SalesOrder.id, SalesOrder.ref).where(SalesOrder.id.in_(list(ids)))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def purchase_orders(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(PurchaseOrder.id, PurchaseOrder.ref).where(PurchaseOrder.id.in_(list(ids)))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def letters_of_credit(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        if not ids:
            return {}
        stmt = select(LetterOfCredit.id, LetterOfCredit.lc_number).where(
            LetterOfCredit.id.in_(list(ids))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def customs_declarations(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        if not ids:
            return {}
        stmt = select(CustomsDeclaration.id, CustomsDeclaration.number).where(
            CustomsDeclaration.id.in_(list(ids))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}
