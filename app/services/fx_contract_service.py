"""Forward contracts: book, list, view, edit, cancel, archive and expire (ADR 0373).

Record only (hard rule 2): EximFlow never books, cancels or settles anything with a bank, so there
is no approval and no outbox item. Forwards are finance data: the endpoints need `finance:read` /
`finance:write`, and everyone who reads one sees its amounts. Events carry the reference and the
status, never amounts; audit entries carry them.

`booked` → `cancelled` (with a spot rate: gain or loss on the balance, rounded once in the quote
currency, ADR 0023) or `expired` (the maturity timer, the day after `maturity_date`, when a balance
is left; it raises a task for finance). Utilisation and rollover set the other statuses.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction, TimerStatus
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.fx_constants import (
    CLOSED_FX_CONTRACT_STATUSES,
    FX_CONTRACT_MATURITY_TIMER,
    FX_CONTRACT_SERIES,
    FX_CONTRACT_SUBJECT,
    OPEN_FX_CONTRACT_STATUSES,
    FxContractStatus,
    maturity_timer_key,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.shipment_constants import OPEN_TASK_STATUSES, TaskSource, TaskStatus
from app.core.tenancy import TenantContext
from app.models.fx_contract import FxContract, FxContractRollover, FxContractUtilisation
from app.models.task import Task
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.fx_contract import FxContractRepository
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import TaskRepository
from app.schemas.fx_contract import (
    FxContractCancel,
    FxContractCreate,
    FxContractRead,
    FxContractRolloverRead,
    FxContractUpdate,
    FxContractUtilisationRead,
    FxContractUtilise,
)
from app.schemas.fx_contract import FxContractRollover as FxContractRolloverIn
from app.schemas.pagination import Page
from app.services.numbering_service import NumberingService
from app.services.payments.money import fits_minor_unit, fmt, round_money
from app.services.record_support import ensure_can_see_archived
from app.validators.iso import validate_currency

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("fx_contracts")

SUBJECT = FX_CONTRACT_SUBJECT
# Who can still be utilised or cancelled: a rolled-over contract keeps its balance under new terms
# (#240). Rolling over is also open to an expired one (its maturity passed with a balance).
USABLE_STATUSES = OPEN_FX_CONTRACT_STATUSES | {FxContractStatus.ROLLED_OVER}
ROLLABLE_STATUSES = USABLE_STATUSES | {FxContractStatus.EXPIRED}
# What a PATCH may change (anything else is a 422 from the schema).
EDITABLE = ("notes", "bank_ref", "bank_party_id")
_AUDITED = (
    "bank_name",
    "bank_party_id",
    "bank_ref",
    "base",
    "quote",
    "amount",
    "rate",
    "booked_on",
    "maturity_date",
    "utilised_amount",
    "balance_amount",
    "status",
    "notes",
)


# ================================================================ pure arithmetic


def cancellation_gain_loss(
    forward_rate: Decimal, spot_rate: Decimal, balance: Decimal, quote: str
) -> Decimal:
    """(forward - spot) x balance in the quote currency, rounded once to its minor unit (half up,
    ADR 0023). Positive is a gain: the bank pays more per unit than the market does today."""
    return round_money((forward_rate - spot_rate) * balance, quote)


def maturity_due_at(maturity_date: date) -> datetime:
    """The maturity timer fires at the start of the day after maturity (UTC)."""
    return datetime.combine(maturity_date + timedelta(days=1), time(0), tzinfo=UTC)


def _rate(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.000001")), "f")


def _snapshot(c: FxContract) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(c, name)
        if isinstance(value, Decimal):
            # 12.5000 from the database and 12.50 from a request are one amount.
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str):
            value = str(value)
        out[name] = value
    return out


def _status_from_history(
    contract: FxContract,
    utilisations: Sequence[FxContractUtilisation],
    rollovers: Sequence[FxContractRollover],
) -> FxContractStatus:
    """The status the recorded utilisations and rollovers give, the latest one deciding."""
    events = [(u.created_at, u.id, False) for u in utilisations]
    events += [(r.created_at, r.id, True) for r in rollovers]
    if not events:
        return FxContractStatus.BOOKED
    if max(events)[2]:
        return FxContractStatus.ROLLED_OVER
    return (
        FxContractStatus.PARTLY_UTILISED
        if contract.balance_amount > 0
        else FxContractStatus.UTILISED
    )


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.FX_CONTRACTS[code].format(**params), details={"code": code})


def _closed(c: FxContract) -> ConflictError:
    return ConflictError(
        copy.FX_CONTRACTS["fx_contract_closed"].format(
            status=copy.FX_CONTRACT_STATUS_LABELS[c.status].lower()
        ),
        details={"code": "fx_contract_closed", "status": c.status},
    )


@dataclass(frozen=True)
class FxContractRepositories:
    contracts: FxContractRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


class FxContractService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: FxContractRepositories,
        numbering: NumberingService,
        *,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._permissions = permissions

    # ================================================================ checks

    @staticmethod
    def _check_currencies(base: str, quote: str) -> None:
        valid = validate_currency(base, tradable=True).ok and validate_currency(quote).ok
        if not valid or base == quote:
            raise _unprocessable("fx_contract_currencies")

    @staticmethod
    def _check_amount(amount: Decimal, currency: str) -> None:
        if not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    async def _check_bank_party(self, party_id: uuid.UUID | None) -> None:
        if party_id is not None and not await self._r.contracts.live_party(party_id):
            raise _unprocessable("bank_party_not_found")

    # ================================================================ writes

    async def create(self, data: FxContractCreate) -> FxContractRead:
        booked_on = data.booked_on or clock.now().date()
        self._check_currencies(data.base, data.quote)
        if data.maturity_date < booked_on:
            raise _unprocessable("fx_contract_dates")
        self._check_amount(data.amount, data.base)
        await self._check_bank_party(data.bank_party_id)
        contract = FxContract(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            ref=await self._numbering.next(FX_CONTRACT_SERIES),
            bank_name=data.bank_name,
            bank_party_id=data.bank_party_id,
            bank_ref=data.bank_ref or data.ref,
            base=data.base,
            quote=data.quote,
            amount=data.amount,
            rate=data.rate,
            booked_on=booked_on,
            maturity_date=data.maturity_date,
            utilised_amount=Decimal(0),
            balance_amount=data.amount,
            status=FxContractStatus.BOOKED.value,
            gain_loss=Decimal(0),
            notes=data.notes,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        contract = await self._r.contracts.add(contract)
        await self._schedule_maturity(contract)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["booked"].format(
                ref=contract.ref,
                bank=contract.bank_name,
                amount=fmt(contract.amount, contract.base),
                rate=f"{_rate(contract.rate)} {contract.quote}",
            )[:500],
            changes=changes_between({}, _snapshot(contract)),
        )
        await self._event(contract, "fx_contract.booked")
        return await self._fresh(contract)

    async def update(
        self, contract_id: uuid.UUID, data: FxContractUpdate, *, expected_version: int
    ) -> FxContractRead:
        contract = await self._writable(contract_id)
        if FxContractStatus(contract.status) in CLOSED_FX_CONTRACT_STATUSES:
            raise _closed(contract)
        ensure_version(expected_version, contract.version)
        sent = data.model_fields_set
        if "bank_party_id" in sent:
            await self._check_bank_party(data.bank_party_id)
        before = _snapshot(contract)
        for name in EDITABLE:
            if name in sent:
                setattr(contract, name, getattr(data, name))
        changes = changes_between(before, _snapshot(contract))
        if not changes:
            return await self._fresh(contract)
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["updated"].format(ref=contract.ref),
            changes=changes,
        )
        await self._event(contract, "fx_contract.updated", fields=sorted(changes))
        return await self._fresh(contract)

    async def cancel(
        self, contract_id: uuid.UUID, data: FxContractCancel, *, expected_version: int
    ) -> FxContractRead:
        contract = await self._writable(contract_id)
        if FxContractStatus(contract.status) not in USABLE_STATUSES:
            raise _closed(contract)
        ensure_version(expected_version, contract.version)
        cancelled_on = data.cancelled_on or clock.now().date()
        if cancelled_on < contract.booked_on:
            raise _unprocessable("fx_contract_cancel_date")
        before = _snapshot(contract)
        loss_or_gain = cancellation_gain_loss(
            contract.rate, data.spot_rate, contract.balance_amount, contract.quote
        )
        contract.status = FxContractStatus.CANCELLED.value
        contract.cancelled_on = cancelled_on
        contract.cancel_reason = data.reason
        contract.cancel_spot_rate = data.spot_rate
        contract.gain_loss = contract.gain_loss + loss_or_gain
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        # Nothing is left to mature.
        await self._r.timers.cancel_for_subject(SUBJECT, contract.id)
        changes = changes_between(before, _snapshot(contract))
        changes.update(
            {
                "cancelled_on": {"from": None, "to": cancelled_on.isoformat()},
                "cancel_reason": {"from": None, "to": data.reason},
                "cancel_spot_rate": {"from": None, "to": f"{data.spot_rate.normalize():f}"},
                "gain_loss": {"from": None, "to": f"{loss_or_gain:f}"},
            }
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["cancelled"].format(ref=contract.ref, reason=data.reason)[
                :500
            ],
            changes=changes,
        )
        await self._event(contract, "fx_contract.cancelled")
        return await self._fresh(contract)

    async def archive(self, contract_id: uuid.UUID, *, expected_version: int) -> None:
        """Only a booked contract with nothing utilised is archived (an entry made by mistake);
        anything further along is cancelled (409 `fx_contract_in_use`)."""
        contract = await self._writable(contract_id)
        in_use = contract.status != FxContractStatus.BOOKED.value or (
            await self._r.contracts.utilisation_count(contract.id) > 0
        )
        if in_use:
            raise ConflictError(
                copy.FX_CONTRACTS["fx_contract_in_use"],
                details={"code": "fx_contract_in_use", "status": contract.status},
            )
        ensure_version(expected_version, contract.version)
        contract.archived_at = clock.now()
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        await self._r.timers.cancel_for_subject(SUBJECT, contract.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["archived"].format(ref=contract.ref),
            changes={"archived_at": {"from": None, "to": contract.archived_at.isoformat()}},
        )
        await self._event(contract, "fx_contract.archived")

    # --- #240 forward utilisation

    async def utilise(
        self, contract_id: uuid.UUID, data: FxContractUtilise, *, expected_version: int
    ) -> FxContractRead:
        """A receipt converted under the contract: the gain or loss against the day's spot is
        (contract rate - spot) x amount in the quote currency, rounded once (ADR 0023)."""
        contract = await self._writable(contract_id)
        if FxContractStatus(contract.status) not in USABLE_STATUSES:
            raise _closed(contract)
        ensure_version(expected_version, contract.version)
        utilised_on = data.utilised_on or clock.now().date()
        if utilised_on < contract.booked_on:
            raise _unprocessable("fx_contract_utilise_date")
        self._check_amount(data.amount, contract.base)
        if data.amount > contract.balance_amount:
            raise _unprocessable(
                "exceeds_forward_balance", balance=fmt(contract.balance_amount, contract.base)
            )
        if data.payment_id is not None:
            await self._check_payment(contract, data.payment_id, data.amount)
        gain_loss = cancellation_gain_loss(
            contract.rate, data.spot_rate, data.amount, contract.quote
        )
        before = _snapshot(contract)
        total_before = contract.gain_loss
        row = await self._r.contracts.add_utilisation(
            FxContractUtilisation(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                fx_contract_id=contract.id,
                payment_id=data.payment_id,
                reference=data.reference,
                amount=data.amount,
                utilised_on=utilised_on,
                spot_rate=data.spot_rate,
                gain_loss=gain_loss,
                created_by=self._ctx.actor_id,
            )
        )
        contract.utilised_amount = contract.utilised_amount + data.amount
        contract.balance_amount = contract.balance_amount - data.amount
        contract.gain_loss = contract.gain_loss + gain_loss
        contract.status = (
            FxContractStatus.UTILISED
            if contract.balance_amount == 0
            else FxContractStatus.PARTLY_UTILISED
        ).value
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        changes = changes_between(before, _snapshot(contract))
        changes["gain_loss"] = {"from": f"{total_before:f}", "to": f"{contract.gain_loss:f}"}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["utilised"].format(
                ref=contract.ref,
                amount=fmt(data.amount, contract.base),
                rate=f"{_rate(data.spot_rate)} {contract.quote}",
            )[:500],
            changes=changes,
        )
        await self._event(contract, "fx_contract.utilised", utilisation_id=str(row.id))
        return await self._fresh(contract)

    async def _check_payment(
        self, contract: FxContract, payment_id: uuid.UUID, amount: Decimal
    ) -> None:
        payment = await self._r.contracts.get_payment(payment_id, lock=True)
        if payment is None:
            raise NotFoundError(copy.FX_CONTRACTS["payment_not_found"])
        if payment.currency != contract.base:
            raise _unprocessable(
                "payment_currency_mismatch", payment=payment.currency, base=contract.base
            )
        used = await self._r.contracts.utilised_against_payment(payment.id)
        if used + amount > payment.amount:
            raise _unprocessable(
                "exceeds_payment", left=fmt(payment.amount - used, payment.currency)
            )

    async def rollover(
        self, contract_id: uuid.UUID, data: FxContractRolloverIn, *, expected_version: int
    ) -> FxContractRead:
        """Move the balance to a later maturity at a new rate. The maturity timer keeps its
        dedupe key, so the old wake-up is replaced (an expired contract's fired timer is re-armed)
        and only the new date can expire the contract."""
        contract = await self._writable(contract_id)
        if (
            FxContractStatus(contract.status) not in ROLLABLE_STATUSES
            or contract.balance_amount <= 0
        ):
            raise _closed(contract)
        ensure_version(expected_version, contract.version)
        if data.to_maturity <= contract.maturity_date:
            raise _unprocessable("rollover_date", date=contract.maturity_date.strftime("%d %b %Y"))
        before = _snapshot(contract)
        await self._r.contracts.add_rollover(
            FxContractRollover(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                fx_contract_id=contract.id,
                from_maturity=contract.maturity_date,
                to_maturity=data.to_maturity,
                from_rate=contract.rate,
                to_rate=data.to_rate,
                rolled_on=data.rolled_on or clock.now().date(),
                amount=contract.balance_amount,
                created_by=self._ctx.actor_id,
            )
        )
        contract.maturity_date = data.to_maturity
        contract.rate = data.to_rate
        contract.status = FxContractStatus.ROLLED_OVER.value
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        await self._schedule_maturity(contract)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["rolled_over"].format(
                ref=contract.ref,
                date=contract.maturity_date.strftime("%d %b %Y"),
                rate=f"{_rate(contract.rate)} {contract.quote}",
            )[:500],
            changes=changes_between(before, _snapshot(contract)),
        )
        await self._event(contract, "fx_contract.rolled_over")
        return await self._fresh(contract)

    async def undo_utilisation(
        self,
        contract_id: uuid.UUID,
        utilisation_id: uuid.UUID,
        *,
        reason: str,
        expected_version: int,
    ) -> FxContractRead:
        """Takes a utilisation back (a mistake): balance, utilised amount, total gain or loss and
        status return to what they were before it (after a rollover, under the new rate and
        maturity). The status is the one the remaining history gives: the last rollover makes it
        `rolled_over`, the last utilisation `partly_utilised` or `utilised`, none `booked`; an
        `expired` contract stays expired. A cancelled one is refused."""
        contract = await self._writable(contract_id)
        was_expired = contract.status == FxContractStatus.EXPIRED.value
        if FxContractStatus(contract.status) not in {
            *USABLE_STATUSES,
            FxContractStatus.UTILISED,
            FxContractStatus.EXPIRED,
        }:
            raise _closed(contract)
        ensure_version(expected_version, contract.version)
        row = await self._r.contracts.get_utilisation(contract.id, utilisation_id)
        if row is None:
            raise NotFoundError(copy.FX_CONTRACTS["utilisation_not_found"])
        before = _snapshot(contract)
        amount, gain_loss = row.amount, row.gain_loss
        total_before = contract.gain_loss
        await self._r.contracts.delete_utilisation(row)
        contract.utilised_amount = contract.utilised_amount - amount
        contract.balance_amount = contract.balance_amount + amount
        contract.gain_loss = contract.gain_loss - gain_loss
        utilisations = (await self._r.contracts.utilisations([contract.id]))[contract.id]
        rollovers = (await self._r.contracts.rollovers([contract.id]))[contract.id]
        if not was_expired:
            # An expired contract stays expired (the balance is just larger again).
            contract.status = _status_from_history(contract, utilisations, rollovers).value
        contract.version += 1
        contract.updated_by = self._ctx.actor_id
        await self._r.contracts.flush()
        if not was_expired and FxContractStatus(contract.status) in USABLE_STATUSES:
            # Balance is back: a maturity that already passed expires it again.
            await self._schedule_maturity(contract)
        changes = changes_between(before, _snapshot(contract))
        changes["gain_loss"] = {"from": f"{total_before:f}", "to": f"{contract.gain_loss:f}"}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=contract.id,
            summary=copy.FX_CONTRACTS["utilisation_undone"].format(
                ref=contract.ref, amount=fmt(amount, contract.base), reason=reason
            )[:500],
            changes=changes,
        )
        await self._event(
            contract, "fx_contract.utilisation_undone", utilisation_id=str(utilisation_id)
        )
        return await self._fresh(contract)

    async def _schedule_maturity(self, contract: FxContract) -> None:
        """One timer per contract (dedupe key): moved to the day after the current maturity, and
        brought back when it had already fired."""
        timer = await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=FX_CONTRACT_MATURITY_TIMER,
            subject_type=SUBJECT,
            subject_id=contract.id,
            due_at=maturity_due_at(contract.maturity_date),
            payload={"maturity_date": contract.maturity_date.isoformat()},
            dedupe_key=maturity_timer_key(contract.id),
        )
        if timer.status != TimerStatus.PENDING.value:
            timer.status = TimerStatus.PENDING.value
            timer.due_at = maturity_due_at(contract.maturity_date)
            timer.payload = {"maturity_date": contract.maturity_date.isoformat()}
            timer.fired_at = None
            timer.attempts = 0
            timer.last_error = None
            await self._r.timers.flush()

    async def _writable(self, contract_id: uuid.UUID) -> FxContract:
        """Order of answers (ADR 0074): 404, archived (409), then status and version."""
        contract = await self._r.contracts.get_one(contract_id, lock=True)
        if contract is None:
            raise NotFoundError(copy.FX_CONTRACTS["not_found"])
        if contract.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        return contract

    async def _event(self, contract: FxContract, type_: str, **extra: Any) -> None:
        await emit_event(self._ctx, self._r.events, contract, type_, **extra)

    # ================================================================ reads

    async def get(self, contract_id: uuid.UUID) -> FxContractRead:
        contract = await self._r.contracts.get_one(contract_id)
        if contract is None:
            raise NotFoundError(copy.FX_CONTRACTS["not_found"])
        (read,) = await self._reads([contract])
        return read

    async def list(
        self,
        *,
        statuses: Sequence[FxContractStatus] | None,
        base: str | None,
        maturity_before: date | None,
        include_archived: bool = False,
        cursor: str | None,
        limit: int | None,
    ) -> Page[FxContractRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._r.contracts.search(
            statuses=[s.value for s in statuses] if statuses else None,
            base=base.strip().upper() if base else None,
            maturity_before=maturity_before,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _fresh(self, contract: FxContract) -> FxContractRead:
        await self._r.contracts.flush()
        await self._r.contracts.refresh(contract)
        (read,) = await self._reads([contract])
        return read

    async def _reads(self, rows: Sequence[FxContract]) -> builtins.list[FxContractRead]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        utilisations = await self._r.contracts.utilisations(ids)
        rollovers = await self._r.contracts.rollovers(ids)
        return [_read(r, utilisations.get(r.id, []), rollovers.get(r.id, [])) for r in rows]


async def emit_event(
    ctx: TenantContext, events: EventRepository, contract: FxContract, type_: str, **extra: Any
) -> None:
    # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
    await events.append(
        ctx,
        type=type_,
        subject_type=SUBJECT,
        subject_id=contract.id,
        payload={
            "label": copy.FX_CONTRACT_EVENTS[type_],
            "ref": contract.ref,
            "status": contract.status,
            **extra,
        },
    )


def _read(
    c: FxContract,
    utilisations: Sequence[FxContractUtilisation],
    rollovers: Sequence[FxContractRollover],
) -> FxContractRead:
    return FxContractRead(
        id=c.id,
        ref=c.ref,
        bank_name=c.bank_name,
        bank_party_id=c.bank_party_id,
        bank_ref=c.bank_ref,
        base=c.base,
        quote=c.quote,
        amount=c.amount,
        rate=c.rate,
        booked_on=c.booked_on,
        maturity_date=c.maturity_date,
        utilised_amount=c.utilised_amount,
        balance_amount=c.balance_amount,
        status=FxContractStatus(c.status),
        status_label=copy.FX_CONTRACT_STATUS_LABELS[c.status],
        utilisations=[
            FxContractUtilisationRead(
                id=u.id,
                payment_id=u.payment_id,
                reference=u.reference,
                amount=u.amount,
                utilised_on=u.utilised_on,
                spot_rate=u.spot_rate,
                gain_loss=u.gain_loss,
            )
            for u in utilisations
        ],
        rollovers=[
            FxContractRolloverRead(
                id=r.id,
                from_maturity=r.from_maturity,
                to_maturity=r.to_maturity,
                from_rate=r.from_rate,
                to_rate=r.to_rate,
                rolled_on=r.rolled_on,
                amount=r.amount,
            )
            for r in rollovers
        ],
        cancelled_on=c.cancelled_on,
        cancel_reason=c.cancel_reason,
        cancel_spot_rate=c.cancel_spot_rate,
        gain_loss=c.gain_loss,
        notes=c.notes,
        amounts_visible=True,
        archived_at=c.archived_at,
        version=c.version,
        created_at=c.created_at,
    )


# ================================================================ maturity timer


async def handle_fx_contract_maturity(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """The day after maturity: a contract still open with a balance becomes `expired` and finance
    gets one task to utilise, roll over or cancel it. Idempotent: an expired (or otherwise closed)
    contract is left alone, and the task carries the timer's dedupe key. A stale timer (the
    maturity moved, the contract was archived) does nothing."""
    contracts = uow.repo(FxContractRepository)
    contract = await contracts.get_one(job.subject_id, lock=True)
    expected = str(job.payload.get("maturity_date", ""))
    if (
        contract is None
        or contract.archived_at is not None
        or contract.maturity_date.isoformat() != expected
        or FxContractStatus(contract.status) not in USABLE_STATUSES
        or contract.balance_amount <= 0
    ):
        log.info("fx_contract_maturity_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or maturity_timer_key(contract.id)
    before = contract.status
    contract.status = FxContractStatus.EXPIRED.value
    contract.version += 1
    contract.updated_by = None
    await contracts.flush()
    balance = fmt(contract.balance_amount, contract.base)
    await uow.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SUBJECT,
        subject_id=contract.id,
        summary=copy.FX_CONTRACTS["expired"].format(ref=contract.ref, balance=balance)[:500],
        changes={"status": {"from": before, "to": contract.status}},
    )
    tasks = uow.repo(TaskRepository)
    task = await tasks.get_by_dedupe_key(key)
    if task is not None and TaskStatus(task.status) not in OPEN_TASK_STATUSES:
        # An earlier maturity's task was finished (a rollover since): this maturity gets its own.
        key = f"{key}:{contract.maturity_date.isoformat()}"
        task = await tasks.get_by_dedupe_key(key)
    if task is None:
        title = copy.FX_CONTRACTS["matured_task"].format(ref=contract.ref)
        task = await tasks.add(
            Task(
                tenant_id=ctx.tenant_id,
                # The task lives on the contract (its page shows it, ADR 0075); finance reads it.
                record_type=SUBJECT,
                record_id=contract.id,
                subject_type=SUBJECT,
                subject_id=contract.id,
                title=title[:300],
                detail=copy.FX_CONTRACTS["matured_detail"].format(
                    balance=balance,
                    bank=contract.bank_name,
                    rate=f"{_rate(contract.rate)} {contract.quote}",
                    date=contract.maturity_date.strftime("%d %b %Y"),
                ),
                status=TaskStatus.OPEN.value,
                due_at=clock.now(),
                source=TaskSource.TIMER.value,
                dedupe_key=key,
            )
        )
        await uow.audit.record(
            ctx,
            action=AuditAction.CREATE,
            subject_type="task",
            subject_id=task.id,
            summary=title[:500],
        )
    await emit_event(
        ctx,
        uow.events,
        contract,
        "fx_contract.expired",
        task_id=str(task.id),
        maturity_date=contract.maturity_date.isoformat(),
        actor=ActorType.SYSTEM.value,
    )


def register_fx_contract_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(FX_CONTRACT_MATURITY_TIMER, handle_fx_contract_maturity)
