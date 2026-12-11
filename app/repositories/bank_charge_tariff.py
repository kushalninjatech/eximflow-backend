"""Bank charge tariffs (#672): per account, the live ones for many accounts at once, and the
latest-live check a new tariff must pass; plus the two money-at-risk reads of #672 (refund claims
held, receipts with bank charges). One statement each, so query counts do not grow with the data.
Restricted members get an explicit `entity_id IN (...)` as well as the session's entity filter
(ADR 0130, the `AlertMoneyLcQueries._in_scope` pattern)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.alert_constants import MAX_PER_SOURCE
from app.core.payment_constants import IncentiveStatus
from app.db.entities import entity_scope
from app.models.bank_charge_dispute import BankChargeDispute  # --- #876
from app.models.bank_charge_tariff import BankChargeTariff
from app.models.company import CompanyBankAccount
from app.models.payments import IncentiveClaim, PaymentReceived
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository

HELD_STATUSES = (IncentiveStatus.ELIGIBLE, IncentiveStatus.CLAIMED, IncentiveStatus.SANCTIONED)


@dataclass(frozen=True)
class HeldRefundRow:
    id: uuid.UUID
    pack_code: str
    programme_code: str
    shipment_ref: str
    currency: str
    owed: Decimal
    declaration_ref: str | None
    declaration_date: date


@dataclass(frozen=True)
class ChargedReceiptRow:
    id: uuid.UUID
    bank_account_id: uuid.UUID
    bank_label: str
    currency: str
    amount: Decimal
    bank_charges: Decimal
    value_date: date
    bank_reference: str | None


def _in_scope(db: AsyncSession, *models: Any) -> builtins.list[ColumnElement[bool]]:
    scope = entity_scope(db.sync_session)
    if scope is None:
        return []
    allowed = sorted(scope)
    return [m.entity_id.in_(allowed) for m in models]


class BankChargeTariffRepository(BaseRepository[BankChargeTariff]):
    model = BankChargeTariff

    async def account(self, bank_account_id: uuid.UUID) -> CompanyBankAccount | None:
        """The company bank account, archived or not; an ORM select so a restricted member's
        entity filter applies (ADR 0130)."""
        stmt = select(CompanyBankAccount).where(CompanyBankAccount.id == bank_account_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_account(
        self, bank_account_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[BankChargeTariff]:
        stmt = select(BankChargeTariff).where(BankChargeTariff.bank_account_id == bank_account_id)
        if not include_archived:
            stmt = stmt.where(BankChargeTariff.archived_at.is_(None))
        stmt = stmt.order_by(
            BankChargeTariff.currency,
            BankChargeTariff.effective_from.desc(),
            BankChargeTariff.id,
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def get_on_account(
        self, bank_account_id: uuid.UUID, tariff_id: uuid.UUID, *, lock: bool = False
    ) -> BankChargeTariff | None:
        stmt = select(BankChargeTariff).where(
            BankChargeTariff.id == tariff_id,
            BankChargeTariff.bank_account_id == bank_account_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_from_on_or_after(
        self, bank_account_id: uuid.UUID, currency: str, effective_from: date
    ) -> bool:
        """A live tariff of the account and currency starts on or after `effective_from`."""
        stmt = (
            select(BankChargeTariff.id)
            .where(
                BankChargeTariff.bank_account_id == bank_account_id,
                BankChargeTariff.currency == currency,
                BankChargeTariff.archived_at.is_(None),
                BankChargeTariff.effective_from >= effective_from,
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).first() is not None

    async def live_for_accounts(
        self, bank_account_ids: Collection[uuid.UUID]
    ) -> builtins.list[BankChargeTariff]:
        """Every live tariff of these accounts, in one statement."""
        if not bank_account_ids:
            return []
        stmt = (
            select(BankChargeTariff)
            .where(
                BankChargeTariff.bank_account_id.in_(sorted(bank_account_ids)),
                BankChargeTariff.archived_at.is_(None),
            )
            .order_by(BankChargeTariff.bank_account_id, BankChargeTariff.effective_from)
        )
        return list((await self.db.execute(stmt)).scalars().all())


class RefundsAndChargesQueries:
    """Read-only queries of the two #672 money-at-risk kinds."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def refunds_held(
        self, programmes: Collection[tuple[str, str]], declared_on_or_before: date
    ) -> builtins.list[HeldRefundRow]:
        """Claims of these `(pack_code, programme_code)` still owed, declared on or before the
        date: eligible without blockers, claimed or sanctioned, with a currency."""
        if not programmes:
            return []
        owed = func.coalesce(IncentiveClaim.claimed_amount, IncentiveClaim.expected_amount) - (
            func.coalesce(IncentiveClaim.received_amount, 0)
        )
        stmt = (
            select(
                IncentiveClaim.id,
                IncentiveClaim.pack_code,
                IncentiveClaim.programme_code,
                Shipment.ref,
                IncentiveClaim.currency,
                owed,
                IncentiveClaim.declaration_ref,
                IncentiveClaim.declaration_date,
            )
            .join(Shipment, Shipment.id == IncentiveClaim.shipment_id)
            .where(
                tuple_(IncentiveClaim.pack_code, IncentiveClaim.programme_code).in_(
                    sorted(programmes)
                ),
                IncentiveClaim.status.in_([s.value for s in HELD_STATUSES]),
                or_(
                    IncentiveClaim.status != IncentiveStatus.ELIGIBLE.value,
                    func.jsonb_array_length(IncentiveClaim.blockers) == 0,
                ),
                IncentiveClaim.currency.is_not(None),
                IncentiveClaim.declaration_date.is_not(None),
                IncentiveClaim.declaration_date <= declared_on_or_before,
                owed > 0,
                *_in_scope(self.db, IncentiveClaim),
            )
            .order_by(IncentiveClaim.declaration_date, IncentiveClaim.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            HeldRefundRow(r[0], r[1], r[2], r[3], r[4], Decimal(r[5]), r[6], r[7])
            for r in (await self.db.execute(stmt)).all()
            if r[4] is not None and r[7] is not None
        ]

    async def charged_receipts(self, value_on_or_after: date) -> builtins.list[ChargedReceiptRow]:
        """Receipts into a company account with bank charges, dated on or after the date, without
        a live answer from the bank (#876)."""
        stmt = (
            select(
                PaymentReceived.id,
                PaymentReceived.bank_account_id,
                CompanyBankAccount.label,
                PaymentReceived.currency,
                PaymentReceived.amount,
                PaymentReceived.bank_charges,
                PaymentReceived.value_date,
                PaymentReceived.bank_reference,
            )
            .join(CompanyBankAccount, CompanyBankAccount.id == PaymentReceived.bank_account_id)
            .where(
                and_(
                    PaymentReceived.bank_charges > 0,
                    PaymentReceived.value_date >= value_on_or_after,
                ),
                # --- #876 a receipt with a live answer from the bank is no longer listed
                ~exists().where(
                    BankChargeDispute.payment_id == PaymentReceived.id,
                    BankChargeDispute.archived_at.is_(None),
                ),
                *_in_scope(self.db, PaymentReceived),
            )
            .order_by(PaymentReceived.value_date, PaymentReceived.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            ChargedReceiptRow(r[0], r[1], r[2], r[3], Decimal(r[4]), Decimal(r[5]), r[6], r[7])
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None and r[5] is not None
        ]
