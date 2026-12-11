"""Bank charge tariffs (#672, SET-04, ADR 0701 §"#672"): what the bank agreed to deduct from an
inward remittance on a company bank account, entered once by finance. Immutable: a change is a
newer tariff (a later `effective_from`, else 409 `tariff_not_latest`); archiving withdraws one.
Every write has an audit row and an event.

`agreed_charge` is the pure rule money at risk compares the recorded charges with."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.copy.bank_charge_tariffs import BANK_CHARGE_TARIFF
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.money_at_risk_constants import BANK_CHARGE_TARIFF_SUBJECT
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.bank_charge_tariff import BankChargeTariff
from app.models.company import CompanyBankAccount
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_charge_tariff import BankChargeTariffRepository
from app.schemas.bank_charge_tariff import BankChargeTariffCreate, BankChargeTariffRead
from app.services.record_support import ensure_can_see_archived

CENT = Decimal("0.01")
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class TariffTerms:
    """The figures of a tariff the rule reads (a row or a test's literal)."""

    flat_amount: Decimal
    percent: Decimal | None
    min_amount: Decimal | None
    max_amount: Decimal | None
    tax_percent: Decimal


def agreed_charge(
    tariff: TariffTerms | BankChargeTariff, amount: Decimal, charges: Decimal
) -> Decimal:
    """What the bank may deduct from a receipt credited `amount` with `charges` deducted: flat +
    percent of the gross remitted sum (`amount + charges`), then the minimum and maximum, then
    tax; rounded half-up to 2 decimals."""
    fee = Decimal(tariff.flat_amount)
    if tariff.percent is not None:
        fee += Decimal(tariff.percent) / HUNDRED * (amount + charges)
    if tariff.min_amount is not None:
        fee = max(fee, Decimal(tariff.min_amount))
    if tariff.max_amount is not None:
        fee = min(fee, Decimal(tariff.max_amount))
    fee *= 1 + Decimal(tariff.tax_percent) / HUNDRED
    return fee.quantize(CENT, rounding=ROUND_HALF_UP)


def overcharge(agreed: Decimal, charged: Decimal) -> Decimal | None:
    """The excess over the agreed charge, or None when it is rounding noise (at most 1% of the
    agreed charge, and never 0.01 or less)."""
    excess = charged - agreed
    if excess > max(agreed / HUNDRED, CENT):
        return excess
    return None


class BankChargeTariffService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        tariffs: BankChargeTariffRepository,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._permissions = permissions
        self._tariffs = tariffs
        self._audit = audit
        self._events = events

    async def list(
        self, bank_account_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[BankChargeTariffRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._account(bank_account_id)
        rows = await self._tariffs.for_account(bank_account_id, include_archived=include_archived)
        return [BankChargeTariffRead.model_validate(r) for r in rows]

    async def create(
        self, bank_account_id: uuid.UUID, data: BankChargeTariffCreate
    ) -> BankChargeTariffRead:
        account = await self._account(bank_account_id)
        if account.archived_at is not None:
            raise ConflictError(
                BANK_CHARGE_TARIFF["account_archived"], details={"code": "bank_account_archived"}
            )
        if await self._tariffs.live_from_on_or_after(
            bank_account_id, data.currency, data.effective_from
        ):
            raise ConflictError(
                BANK_CHARGE_TARIFF["not_latest"], details={"code": "tariff_not_latest"}
            )
        row = await self._tariffs.add(
            BankChargeTariff(
                tenant_id=self._ctx.tenant_id,
                bank_account_id=bank_account_id,
                currency=data.currency,
                flat_amount=data.flat_amount,
                percent=data.percent,
                min_amount=data.min_amount,
                max_amount=data.max_amount,
                tax_percent=data.tax_percent,
                effective_from=data.effective_from,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._tariffs.refresh(row)
        await self._log(row, AuditAction.CREATE, "created")
        return BankChargeTariffRead.model_validate(row)

    async def archive(
        self, bank_account_id: uuid.UUID, tariff_id: uuid.UUID, *, expected_version: int
    ) -> None:
        await self._account(bank_account_id)
        row = await self._tariffs.get_on_account(bank_account_id, tariff_id, lock=True)
        if row is None:
            raise NotFoundError(BANK_CHARGE_TARIFF["not_found"])
        # Status before version: a repeat with an old ETag gets the meaningful 409.
        if row.archived_at is not None:
            raise ConflictError(
                BANK_CHARGE_TARIFF["already_archived"], details={"code": "already_archived"}
            )
        ensure_version(expected_version, row.version)
        row.archived_at = clock.now()
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._tariffs.flush()
        await self._log(row, AuditAction.DELETE, "archived")

    async def _account(self, bank_account_id: uuid.UUID) -> CompanyBankAccount:
        account = await self._tariffs.account(bank_account_id)
        if account is None:
            raise NotFoundError(copy.BANK["account_not_found"])
        return account

    async def _log(self, row: BankChargeTariff, action: AuditAction, event: str) -> None:
        summary = BANK_CHARGE_TARIFF[event].format(
            currency=row.currency, date=_day(row.effective_from)
        )
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=BANK_CHARGE_TARIFF_SUBJECT,
            subject_id=row.id,
            summary=summary,
        )
        await self._events.append(
            self._ctx,
            type=f"{BANK_CHARGE_TARIFF_SUBJECT}.{event}",
            subject_type=BANK_CHARGE_TARIFF_SUBJECT,
            subject_id=row.id,
            payload={
                "bank_account_id": str(row.bank_account_id),
                "currency": row.currency,
                "effective_from": row.effective_from.isoformat(),
            },
        )


def _day(value: date) -> str:
    return value.isoformat()
