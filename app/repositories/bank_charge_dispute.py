"""The bank's answers to bank-charge disputes (#876): per receipt, the live one, and the insert
that maps the one-live-answer index to `LiveDisputeExistsError`."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.bank_charge_dispute import BankChargeDispute
from app.repositories.base import BaseRepository

UNIQUE_LIVE = "uq_bank_charge_disputes_payment_live"


class LiveDisputeExistsError(Exception):
    """A parallel request recorded the receipt's live answer first (the unique index caught it)."""


class BankChargeDisputeRepository(BaseRepository[BankChargeDispute]):
    model = BankChargeDispute

    async def for_payment(
        self, payment_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[BankChargeDispute]:
        """The receipt's answers, newest first."""
        stmt = select(BankChargeDispute).where(BankChargeDispute.payment_id == payment_id)
        if not include_archived:
            stmt = stmt.where(BankChargeDispute.archived_at.is_(None))
        stmt = stmt.order_by(BankChargeDispute.created_at.desc(), BankChargeDispute.id.desc())
        return list((await self.db.execute(stmt)).scalars().all())

    async def live_for_payment(self, payment_id: uuid.UUID) -> BankChargeDispute | None:
        stmt = select(BankChargeDispute).where(
            BankChargeDispute.payment_id == payment_id,
            BankChargeDispute.archived_at.is_(None),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_on_payment(
        self, payment_id: uuid.UUID, dispute_id: uuid.UUID, *, lock: bool = False
    ) -> BankChargeDispute | None:
        stmt = select(BankChargeDispute).where(
            BankChargeDispute.id == dispute_id,
            BankChargeDispute.payment_id == payment_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_live(self, row: BankChargeDispute) -> BankChargeDispute:
        """Insert in a savepoint, so a lost race leaves the transaction usable."""
        try:
            async with self.db.begin_nested():
                self.db.add(row)
                await self.db.flush()
        except IntegrityError as exc:
            if UNIQUE_LIVE in str(exc.orig):
                raise LiveDisputeExistsError from exc
            raise
        await self.db.refresh(row)
        return row
