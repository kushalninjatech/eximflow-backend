"""Presentations received under import LCs (#350): tenant-scoped reads and row locks."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.constants import TimerStatus
from app.core.rules_constants import LCPresentationReceivedStatus
from app.models.entity import LegalEntity
from app.models.lc_presentation_received import LCPresentationReceived
from app.models.letter_of_credit import LetterOfCredit
from app.models.money import OutgoingPayment
from app.models.outbox import Timer
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository
from app.repositories.letter_of_credit import DrawnTotals, LCTradeRepository


class LCPresentationReceivedRepository(BaseRepository[LCPresentationReceived]):
    model = LCPresentationReceived

    async def locked(self, presentation_id: uuid.UUID) -> LCPresentationReceived | None:
        stmt = (
            select(LCPresentationReceived)
            .where(LCPresentationReceived.id == presentation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCPresentationReceived]:
        stmt = (
            select(LCPresentationReceived)
            .where(LCPresentationReceived.letter_of_credit_id == lc_id)
            .order_by(LCPresentationReceived.notified_on.desc(), LCPresentationReceived.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def by_outgoing_payment(
        self, outgoing_payment_id: uuid.UUID
    ) -> LCPresentationReceived | None:
        """The presentation a payment out pays (locked: the hook moves it)."""
        stmt = (
            select(LCPresentationReceived)
            .where(LCPresentationReceived.outgoing_payment_id == outgoing_payment_id)
            .with_for_update()
            # #635: found by the payment's exact link, across legal entities (the hook runs
            # under the payer's entity scope; only the payment hook calls this).
            .execution_options(populate_existing=True, entity_scope=False)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def reference_taken(
        self, lc_id: uuid.UUID, reference: str, *, exclude: uuid.UUID | None = None
    ) -> bool:
        stmt = select(LCPresentationReceived.id).where(
            LCPresentationReceived.letter_of_credit_id == lc_id,
            LCPresentationReceived.reference == reference,
            LCPresentationReceived.status != "cancelled",
        )
        if exclude is not None:
            stmt = stmt.where(LCPresentationReceived.id != exclude)
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def lc(
        self, lc_id: uuid.UUID, *, lock: bool = False, all_entities: bool = False
    ) -> LetterOfCredit | None:
        stmt = select(LetterOfCredit).where(LetterOfCredit.id == lc_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        if all_entities:  # #635: the payment hook only
            stmt = stmt.execution_options(entity_scope=False)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def lc_numbers(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        if not ids:
            return {}
        stmt = select(LetterOfCredit.id, LetterOfCredit.lc_number).where(
            LetterOfCredit.id.in_(list(set(ids)))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def payment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(OutgoingPayment.id, OutgoingPayment.ref).where(
            OutgoingPayment.id.in_(list(set(ids)))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def locale(
        self, tenant_id: uuid.UUID, entity_id: uuid.UUID | None = None
    ) -> tuple[str, str]:
        """The workspace's time zone, and the country of the legal entity (else the
        workspace's)."""
        stmt = select(Tenant.timezone, Tenant.country).where(Tenant.id == tenant_id)
        row = (await self.db.execute(stmt)).one_or_none()
        zone, country = (str(row[0] or "UTC"), str(row[1] or "")) if row else ("UTC", "")
        if entity_id is not None:
            entity_country = (
                await self.db.execute(
                    select(LegalEntity.country).where(LegalEntity.id == entity_id)
                )
            ).scalar_one_or_none()
            if entity_country:
                country = str(entity_country)
        return zone, country

    async def payment(
        self, outgoing_payment_id: uuid.UUID, *, all_entities: bool = False
    ) -> OutgoingPayment | None:
        stmt = select(OutgoingPayment).where(OutgoingPayment.id == outgoing_payment_id)
        if all_entities:  # #635: the payment hook only
            stmt = stmt.execution_options(entity_scope=False)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def rearm_timer(self, timer: Timer, *, due_at: datetime, payload: dict[str, Any]) -> None:
        """A fired (or parked) decision reminder fires again for a new deadline date."""
        timer.status = TimerStatus.PENDING.value
        timer.due_at = due_at
        timer.payload = payload
        timer.fired_at = None
        timer.attempts = 0
        timer.last_error = None
        await self.db.flush()

    # --- #635 import LC presentations: available balance
    async def lcs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LetterOfCredit]:
        """The LCs of a page, in one query."""
        if not ids:
            return {}
        stmt = select(LetterOfCredit).where(LetterOfCredit.id.in_(list(set(ids))))
        return {lc.id: lc for lc in (await self.db.execute(stmt)).scalars()}

    async def balance_inputs(
        self, lc_ids: Sequence[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, DrawnTotals], dict[tuple[uuid.UUID, uuid.UUID], Decimal]]:
        """Per LC, drawn/settled totals (`LCTradeRepository.totals`), and per (lc_id,
        presentation_id) in `under_review`, its amount: the caller sums the others'. Two queries
        for a page."""
        if not lc_ids:
            return {}, {}
        ids = list(set(lc_ids))
        totals = await LCTradeRepository(self.db).totals(ids)
        stmt = select(
            LCPresentationReceived.letter_of_credit_id,
            LCPresentationReceived.id,
            LCPresentationReceived.amount,
        ).where(
            LCPresentationReceived.letter_of_credit_id.in_(ids),
            LCPresentationReceived.status == LCPresentationReceivedStatus.UNDER_REVIEW.value,
        )
        pending = {(row[0], row[1]): Decimal(row[2]) for row in (await self.db.execute(stmt)).all()}
        return totals, pending

    # --- end #635
