"""Read-only queries for the money and letter-of-credit alert sources (#668, ADR 0700).

One statement per kind, so the feed's query count does not grow with the data. Every entity-scoped
model a statement reads carries an explicit `entity_id IN (...)` for a restricted member (ADR 0130:
the `AlertQueries._in_scope` pattern). Forward contracts have no legal entity: a restricted member
gets none of them."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.alert_constants import MAX_PER_SOURCE
from app.core.bank_constants import BankSubmissionStatus, LCLinkType
from app.core.fx_constants import FxContractStatus
from app.core.payment_constants import IncentiveStatus, RealisationStatus
from app.core.rules_constants import LCAmendmentStatus, LCRole, LCStatus
from app.db.entities import entity_scope
from app.models.bank_submission import BankSubmission
from app.models.fx_contract import FxContract
from app.models.letter_of_credit import LCAmendment, LCLink, LetterOfCredit
from app.models.payments import IncentiveClaim, Invoice, RealisationRecord
from app.models.shipment import Shipment
from app.models.shipment_execution import TransportDocument

SHIPMENT_OPEN_STATUSES = (
    LCStatus.RECEIVED,
    LCStatus.UNDER_REVIEW,
    LCStatus.AMENDMENT_REQUESTED,
    LCStatus.ACCEPTED,
)
PRESENTATION_OPEN_STATUSES = (*SHIPMENT_OPEN_STATUSES, LCStatus.UTILIZED)
AMENDMENT_ENDED_STATUSES = (LCStatus.CLOSED, LCStatus.CANCELLED, LCStatus.EXPIRED)
FORWARD_OPEN_STATUSES = (FxContractStatus.BOOKED, FxContractStatus.PARTLY_UTILISED)
INCENTIVE_OPEN_STATUSES = (
    IncentiveStatus.CLAIMED,
    IncentiveStatus.SANCTIONED,
    IncentiveStatus.RECEIVED,
)


@dataclass(frozen=True)
class EbrcRow:
    id: uuid.UUID
    invoice_ref: str | None
    currency: str
    amount: Decimal
    realised_on: date


@dataclass(frozen=True)
class LcShipmentRow:
    id: uuid.UUID
    lc_number: str
    latest_shipment_date: date


@dataclass(frozen=True)
class LcPresentationRow:
    id: uuid.UUID
    lc_number: str
    currency: str
    amount: Decimal
    expiry_date: date
    presentation_days: int
    shipped_on: date


@dataclass(frozen=True)
class LcAmendmentRow:
    id: uuid.UUID
    amendment_no: int
    created_at: datetime
    lc_id: uuid.UUID
    lc_number: str


@dataclass(frozen=True)
class ForwardRow:
    id: uuid.UUID
    ref: str
    base: str
    balance_amount: Decimal
    maturity_date: date


@dataclass(frozen=True)
class IncentiveRow:
    id: uuid.UUID
    pack_code: str
    programme_code: str
    shipment_ref: str
    currency: str
    shortfall: Decimal
    status: str
    claim_deadline: date | None


class AlertMoneyLcQueries:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _in_scope(self, *models: Any) -> builtins.list[ColumnElement[bool]]:
        scope = entity_scope(self.db.sync_session)
        if scope is None:
            return []
        allowed = sorted(scope)
        return [m.entity_id.in_(allowed) for m in models]

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _lc_shipment_match() -> ColumnElement[bool]:
        """A transport document on the LC's shipment or on one linked to it."""
        linked = (
            select(LCLink.shipment_id)
            .where(
                LCLink.lc_id == LetterOfCredit.id,
                LCLink.link_type == LCLinkType.SHIPMENT.value,
                LCLink.archived_at.is_(None),
            )
            .correlate(LetterOfCredit)
        )
        return or_(
            TransportDocument.shipment_id == LetterOfCredit.shipment_id,
            TransportDocument.shipment_id.in_(linked),
        )

    # ------------------------------------------------------------------ money

    async def ebrc_missing(self, realised_before: date, deadline_after: date) -> list[EbrcRow]:
        """Open realisation records realised on or before `realised_before`, with no certificate
        and a deadline that is not yet a proceeds alert (none, or after `deadline_after`)."""
        stmt = (
            select(
                RealisationRecord.id,
                Invoice.ref,
                RealisationRecord.currency,
                RealisationRecord.amount,
                RealisationRecord.realised_on,
            )
            .join(Invoice, Invoice.id == RealisationRecord.invoice_id)
            .where(
                RealisationRecord.status == RealisationStatus.OPEN.value,
                RealisationRecord.certificate_id.is_(None),
                RealisationRecord.realised_on <= realised_before,
                or_(
                    RealisationRecord.deadline.is_(None),
                    RealisationRecord.deadline > deadline_after,
                ),
                *self._in_scope(Invoice),
            )
            .order_by(RealisationRecord.realised_on, RealisationRecord.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            EbrcRow(r[0], r[1], r[2], Decimal(r[3]), r[4])
            for r in (await self.db.execute(stmt)).all()
        ]

    async def forwards_maturing(self, until: date) -> list[ForwardRow]:
        if entity_scope(self.db.sync_session) is not None:
            return []
        stmt = (
            select(
                FxContract.id,
                FxContract.ref,
                FxContract.base,
                FxContract.balance_amount,
                FxContract.maturity_date,
            )
            .where(
                FxContract.archived_at.is_(None),
                FxContract.status.in_([s.value for s in FORWARD_OPEN_STATUSES]),
                FxContract.balance_amount > 0,
                FxContract.maturity_date <= until,
            )
            .order_by(FxContract.maturity_date, FxContract.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            ForwardRow(r[0], r[1], r[2], Decimal(r[3]), r[4])
            for r in (await self.db.execute(stmt)).all()
        ]

    async def incentive_shortfalls(self) -> list[IncentiveRow]:
        shortfall = func.coalesce(IncentiveClaim.claimed_amount, IncentiveClaim.expected_amount) - (
            func.coalesce(IncentiveClaim.received_amount, 0)
        )
        stmt = (
            select(
                IncentiveClaim.id,
                IncentiveClaim.pack_code,
                IncentiveClaim.programme_code,
                Shipment.ref,
                IncentiveClaim.currency,
                shortfall,
                IncentiveClaim.status,
                IncentiveClaim.claim_deadline,
            )
            .join(Shipment, Shipment.id == IncentiveClaim.shipment_id)
            .where(
                IncentiveClaim.status.in_([s.value for s in INCENTIVE_OPEN_STATUSES]),
                IncentiveClaim.currency.is_not(None),
                shortfall > 0,
                *self._in_scope(IncentiveClaim),
            )
            .order_by(IncentiveClaim.claim_deadline.asc().nulls_last(), IncentiveClaim.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            IncentiveRow(r[0], r[1], r[2], r[3], r[4], Decimal(r[5]), r[6], r[7])
            for r in (await self.db.execute(stmt)).all()
            if r[4] is not None
        ]

    # ------------------------------------------------------------------ letters of credit

    def _beneficiary(self, statuses: tuple[LCStatus, ...]) -> builtins.list[ColumnElement[bool]]:
        return [
            LetterOfCredit.role == LCRole.BENEFICIARY.value,
            LetterOfCredit.status.in_([s.value for s in statuses]),
            *self._in_scope(LetterOfCredit),
        ]

    async def shipment_dates_near(self, until: date) -> list[LcShipmentRow]:
        """Beneficiary LCs whose latest shipment date is on or before `until` with no
        on-board transport document on their shipments."""
        shipped = exists().where(
            TransportDocument.on_board_date.is_not(None), self._lc_shipment_match()
        )
        stmt = (
            select(
                LetterOfCredit.id,
                LetterOfCredit.lc_number,
                LetterOfCredit.latest_shipment_date,
            )
            .where(
                *self._beneficiary(SHIPMENT_OPEN_STATUSES),
                LetterOfCredit.latest_shipment_date.is_not(None),
                LetterOfCredit.latest_shipment_date <= until,
                ~shipped.correlate(LetterOfCredit),
            )
            .order_by(LetterOfCredit.latest_shipment_date, LetterOfCredit.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            LcShipmentRow(r[0], r[1], r[2])
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None and r[2] is not None
        ]

    async def presentations_closing(self, until: date) -> list[LcPresentationRow]:
        """Shipped beneficiary LCs with nothing lodged whose presentation deadline is on or
        before `until`; the earliest on-board date of their shipments counts."""
        shipped_on = (
            select(func.min(TransportDocument.on_board_date))
            .where(TransportDocument.on_board_date.is_not(None), self._lc_shipment_match())
            .correlate(LetterOfCredit)
            .scalar_subquery()
        )
        lodged = (
            exists()
            .where(
                BankSubmission.lc_id == LetterOfCredit.id,
                BankSubmission.status.not_in(
                    [BankSubmissionStatus.DRAFT.value, BankSubmissionStatus.CANCELLED.value]
                ),
            )
            .correlate(LetterOfCredit)
        )
        sub = (
            select(
                LetterOfCredit.id,
                LetterOfCredit.lc_number,
                LetterOfCredit.currency,
                LetterOfCredit.amount,
                LetterOfCredit.expiry_date,
                LetterOfCredit.presentation_days,
                shipped_on.label("shipped_on"),
            )
            .where(*self._beneficiary(PRESENTATION_OPEN_STATUSES), ~lodged)
            .subquery()
        )
        deadline = func.least(sub.c.shipped_on + sub.c.presentation_days, sub.c.expiry_date)
        stmt = (
            select(sub)
            .where(sub.c.shipped_on.is_not(None), deadline <= until)
            .order_by(deadline, sub.c.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            LcPresentationRow(r[0], r[1], r[2], Decimal(r[3]), r[4], r[5], r[6])
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None and r[6] is not None
        ]

    async def amendments_pending(self) -> list[LcAmendmentRow]:
        stmt = (
            select(
                LCAmendment.id,
                LCAmendment.amendment_no,
                LCAmendment.created_at,
                LetterOfCredit.id,
                LetterOfCredit.lc_number,
            )
            .join(LetterOfCredit, LetterOfCredit.id == LCAmendment.lc_id)
            .where(
                LCAmendment.status == LCAmendmentStatus.PENDING.value,
                LetterOfCredit.role == LCRole.BENEFICIARY.value,
                LetterOfCredit.status.not_in([s.value for s in AMENDMENT_ENDED_STATUSES]),
                *self._in_scope(LetterOfCredit),
            )
            .order_by(LCAmendment.created_at, LCAmendment.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            LcAmendmentRow(r[0], r[1], r[2], r[3], r[4])
            for r in (await self.db.execute(stmt)).all()
            if r[4] is not None
        ]
