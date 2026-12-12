"""Duty-credit scrips: record, list, view, edit, use, transfer and reverse (ADR 0377).

Some incentive programmes pay in transferable scrips (India's RoDTEP and RoSCTL e-scrips); the
pack says which (`IncentiveProgram.scrip`) and how long they stay valid. Record only: EximFlow
never reads or writes the authority's ledger (ICEGATE), so there is no approval and no outbox
item. Scrips are finance data: the endpoints need `finance:read` / `finance:write`, and everyone
who reads one sees its amounts. Events carry the number and the status, never amounts; audit
entries carry them.

`active` → `partly_used` → `used` / `transferred` (balance 0: `transferred` when the last
movement took the whole remaining balance to another trader), or `expired` (on `expires_on`
with a balance, the expiry timer in `scrip_timers`). A movement entered by mistake is reversed
with a reason, which restores the balance and the status exactly.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.copy import scrip_sales as copy_sales
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.payment_constants import IncentiveStatus
from app.core.tenancy import TenantContext
from app.models.scrip import (
    CLOSED_SCRIP_STATUSES,
    SCRIP_EXPIRY_OFFSETS,
    SCRIP_EXPIRY_TIMER,
    SCRIP_SUBJECT,
    Scrip,
    ScripMovement,
    ScripMovementKind,
    ScripSalePaymentStatus,
    ScripSaleReceipt,
    ScripStatus,
    scrip_timer_key,
)
from app.models.tenant import Tenant
from app.packs.base import IncentiveProgram, ScripTerms
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.scrip import ScripRepository
from app.schemas.pagination import Page
from app.schemas.scrip import (
    ScripCreate,
    ScripMovementRead,
    ScripRead,
    ScripSaleRead,
    ScripSaleReceiptCreate,
    ScripSummary,
    ScripTransfer,
    ScripUpdate,
    ScripUtilise,
)
from app.services import scrip_sales
from app.services.money_support import payment_status
from app.services.payments.money import fits_minor_unit, fmt
from app.services.payments_support import PAYMENT, pack_for, tenant_today, tenant_zone
from app.validators.iso import validate_currency

log = get_logger("scrips")

SUBJECT = SCRIP_SUBJECT
_AUDITED = (
    "number",
    "programme_code",
    "currency",
    "face_value",
    "issued_on",
    "expires_on",
    "utilised_amount",
    "transferred_amount",
    "balance_amount",
    "status",
    "notes",
)
ZERO = Decimal(0)


# ================================================================ pure rules


def scrip_status(
    *,
    face_value: Decimal,
    balance: Decimal,
    last_kind: ScripMovementKind | None,
    expires_on: date,
    today: date,
) -> ScripStatus:
    """The status the amounts and the date call for. Balance 0 is `used`, or `transferred` when
    the last (live) movement was a transfer: it then took the whole remaining balance. A balance
    left on or after `expires_on` has lapsed (`expired`)."""
    if balance <= 0:
        return (
            ScripStatus.TRANSFERRED if last_kind is ScripMovementKind.TRANSFER else ScripStatus.USED
        )
    if today >= expires_on:
        return ScripStatus.EXPIRED
    return ScripStatus.ACTIVE if balance >= face_value else ScripStatus.PARTLY_USED


def timer_due_at(expires_on: date, days_before: int, zone: tzinfo) -> datetime:
    """Expiry timers fire at 00:00 in the workspace's time zone (`zone`), `days_before` days
    before `expires_on` (0: the day), as UTC. The day-0 timer then marks the scrip `expired` on
    the same local day that `_movable`, `_check_date` and the status rule count from: west of
    UTC a midnight-UTC timer would fire while the local date is still the day before."""
    day = expires_on - timedelta(days=days_before)
    return datetime.combine(day, time(0), tzinfo=zone).astimezone(UTC)


def short_name(program: IncentiveProgram) -> str:
    """'RoDTEP' from 'RoDTEP (Remission of Duties and Taxes on Exported Products)'."""
    return program.name.split(" (", 1)[0].strip() or program.code


def _snapshot(s: Scrip) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(s, name)
        if isinstance(value, Decimal):
            # 12.5000 from the database and 12.50 from a request are one amount.
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str):
            value = str(value)
        out[name] = value
    return out


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.SCRIPS[code].format(**params), details={"code": code})


def _closed(s: Scrip) -> ConflictError:
    return ConflictError(
        copy.SCRIPS["scrip_closed"].format(status=copy.SCRIP_STATUS_LABELS[s.status].lower()),
        details={"code": "scrip_closed", "status": s.status},
    )


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")


@dataclass(frozen=True)
class ScripRepositories:
    scrips: ScripRepository
    tenants: TenantRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


class ScripService:
    def __init__(self, ctx: TenantContext, repos: ScripRepositories) -> None:
        self._ctx = ctx
        self._r = repos
        self._tenant_row: Tenant | None = None

    async def _tenant(self) -> Tenant | None:
        if self._tenant_row is None:
            self._tenant_row = await self._r.tenants.get(self._ctx.tenant_id)
        return self._tenant_row

    # ================================================================ checks

    @staticmethod
    def _check_amount(amount: Decimal, currency: str) -> None:
        if not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    async def _check_claims(
        self, claim_ids: Sequence[uuid.UUID], program: IncentiveProgram, currency: str
    ) -> builtins.list[uuid.UUID]:
        """Claims of the same programme with the credit recorded, in the scrip's currency."""
        wanted = list(dict.fromkeys(claim_ids))
        claims = await self._r.scrips.claims(wanted)
        for claim_id in wanted:
            claim = claims.get(claim_id)
            if claim is None:
                raise _unprocessable("incentive_not_found")
            ref = claim.declaration_ref or str(claim.id)
            if claim.programme_code != program.code:
                raise _unprocessable(
                    "incentive_programme_mismatch",
                    programme=program.code,
                    ref=ref,
                    other=claim.programme_code,
                )
            if claim.status != IncentiveStatus.RECEIVED.value or claim.received_amount is None:
                raise _unprocessable("incentive_not_credited", ref=ref)
            if claim.currency != currency:
                raise _unprocessable(
                    "incentive_currency_mismatch",
                    ref=ref,
                    other=claim.currency or "",
                    currency=currency,
                )
        return wanted

    async def _program(self, code: str) -> tuple[str, IncentiveProgram, ScripTerms]:
        pack = pack_for(await self._tenant())
        program = pack.incentive_program(code)
        if program is None:
            raise _unprocessable("programme_unknown", programme=code)
        if program.scrip is None:
            raise _unprocessable("programme_has_no_scrips", programme=short_name(program))
        return pack.code, program, program.scrip

    async def _terms_of(self, s: Scrip) -> tuple[IncentiveProgram | None, ScripTerms | None]:
        program = pack_for(await self._tenant()).incentive_program(s.programme_code)
        return program, program.scrip if program is not None else None

    # ================================================================ writes

    async def create(self, data: ScripCreate) -> ScripRead:
        pack_code, program, terms = await self._program(data.programme_code)
        if not validate_currency(data.currency).ok:
            raise _unprocessable("currency_invalid")
        self._check_amount(data.face_value, data.currency)
        expires_on = data.expires_on or terms.expires_on(data.issued_on)
        if expires_on <= data.issued_on:
            raise _unprocessable("scrip_dates")
        if await self._r.scrips.number_taken(program.code, data.number):
            raise ConflictError(
                copy.SCRIPS["scrip_exists"].format(
                    programme=short_name(program), number=data.number
                ),
                details={"code": "scrip_exists"},
            )
        claim_ids = await self._check_claims(data.incentive_ids, program, data.currency)
        today = tenant_today(await self._tenant())
        scrip = Scrip(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            number=data.number,
            pack_code=pack_code,
            programme_code=program.code,
            currency=data.currency,
            face_value=data.face_value,
            issued_on=data.issued_on,
            expires_on=expires_on,
            utilised_amount=ZERO,
            transferred_amount=ZERO,
            balance_amount=data.face_value,
            status=scrip_status(
                face_value=data.face_value,
                balance=data.face_value,
                last_kind=None,
                expires_on=expires_on,
                today=today,
            ).value,
            notes=data.notes,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        scrip = await self._r.scrips.add(scrip)
        await self._r.scrips.link(self._ctx.tenant_id, scrip.id, claim_ids)
        await self._schedule(scrip, today, moved=False)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=copy.SCRIPS["created"].format(
                number=scrip.number,
                programme=short_name(program),
                amount=fmt(scrip.face_value, scrip.currency),
                expires=_date(scrip.expires_on),
            )[:500],
            changes={
                **changes_between({}, _snapshot(scrip)),
                "incentive_ids": {"from": None, "to": [str(c) for c in claim_ids]},
            },
        )
        await self._event(scrip, "scrip.created", programme_code=scrip.programme_code)
        return await self._fresh(scrip)

    async def update(
        self, scrip_id: uuid.UUID, data: ScripUpdate, *, expected_version: int
    ) -> ScripRead:
        scrip = await self._writable(scrip_id)
        ensure_version(expected_version, scrip.version)
        sent = data.model_fields_set
        before = _snapshot(scrip)
        if "notes" in sent:
            scrip.notes = data.notes
        moved = False
        if "expires_on" in sent and data.expires_on is not None:
            if data.expires_on <= scrip.issued_on:
                raise _unprocessable("scrip_dates")
            moved = data.expires_on != scrip.expires_on
            scrip.expires_on = data.expires_on
        today = tenant_today(await self._tenant())
        if moved:
            # An extension can bring an expired scrip back; an earlier date can expire it.
            scrip.status = (await self._recomputed(scrip, today)).value
        changes = changes_between(before, _snapshot(scrip))
        if not changes:
            return await self._fresh(scrip)
        scrip.version += 1
        scrip.updated_by = self._ctx.actor_id
        await self._r.scrips.flush()
        if moved:
            await self._schedule(scrip, today, moved=True)
            changes["expiry_reason"] = {"from": None, "to": data.expiry_reason}
            summary = copy.SCRIPS["expiry_changed"].format(
                number=scrip.number,
                expires=_date(scrip.expires_on),
                reason=data.expiry_reason or "",
            )
        else:
            summary = copy.SCRIPS["updated"].format(number=scrip.number)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._event(scrip, "scrip.updated", fields=sorted(changes))
        return await self._fresh(scrip)

    async def utilise(
        self, scrip_id: uuid.UUID, data: ScripUtilise, *, expected_version: int
    ) -> ScripRead:
        scrip, on = await self._movable(scrip_id, data.on)
        ensure_version(expected_version, scrip.version)
        self._check_date(scrip, on)
        self._check_movement(scrip, data.amount)
        if data.customs_declaration_id is not None and not (
            await self._r.scrips.customs_declaration_exists(data.customs_declaration_id)
        ):
            raise _unprocessable("customs_declaration_not_found")
        movement = await self._r.scrips.add_movement(
            ScripMovement(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                scrip_id=scrip.id,
                kind=ScripMovementKind.UTILISE.value,
                amount=data.amount,
                on=on,
                reference=data.reference,
                customs_declaration_id=data.customs_declaration_id,
                created_by=self._ctx.actor_id,
            )
        )
        summary = copy.SCRIPS["utilised"].format(
            number=scrip.number,
            amount=fmt(data.amount, scrip.currency),
            reference=data.reference,
        )
        return await self._moved(scrip, movement, "scrip.utilised", summary)

    async def transfer(
        self, scrip_id: uuid.UUID, data: ScripTransfer, *, expected_version: int
    ) -> ScripRead:
        scrip, on = await self._movable(scrip_id, data.on)
        program, terms = await self._terms_of(scrip)
        if terms is None or not terms.transferable:
            name = short_name(program) if program is not None else scrip.programme_code
            raise _unprocessable("scrip_not_transferable", programme=name)
        ensure_version(expected_version, scrip.version)
        self._check_date(scrip, on)
        self._check_movement(scrip, data.amount)
        self._check_amount(data.price, scrip.currency)
        due = await self._check_sale(data, on)
        status = scrip_sales.sale_payment_status(data.price, ZERO, tracked=True)
        movement = await self._r.scrips.add_movement(
            ScripMovement(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                scrip_id=scrip.id,
                kind=ScripMovementKind.TRANSFER.value,
                amount=data.amount,
                on=on,
                counterparty=data.counterparty,
                price=data.price,
                buyer_party_id=data.buyer_party_id,
                payment_due_on=due,
                received_amount=ZERO,
                payment_status=status.value,
                created_by=self._ctx.actor_id,
            )
        )
        summary = copy.SCRIPS["transferred"].format(
            number=scrip.number,
            amount=fmt(data.amount, scrip.currency),
            counterparty=data.counterparty,
            price=fmt(data.price, scrip.currency),
        )
        return await self._moved(scrip, movement, "scrip.transferred", summary)

    async def reverse(
        self,
        scrip_id: uuid.UUID,
        movement_id: uuid.UUID,
        *,
        reason: str,
        expected_version: int,
    ) -> ScripRead:
        """Undo a movement entered by mistake: it stays in the history with the reason; the
        balance and the status come back exactly as the remaining movements make them."""
        reason = reason.strip()
        if not reason:
            raise _unprocessable("reversal_reason")
        scrip = await self._writable(scrip_id)
        movement = await self._r.scrips.movement(scrip.id, movement_id, lock=True)
        if movement is None:
            raise NotFoundError(copy.SCRIPS["movement_not_found"])
        if movement.reversed_at is not None:
            raise ConflictError(
                copy.SCRIPS["movement_reversed"], details={"code": "movement_reversed"}
            )
        if movement.kind == ScripMovementKind.TRANSFER.value and scrip_sales.live(
            (await self._r.scrips.receipts([scrip.id])).get(movement.id, [])
        ):
            raise ConflictError(
                copy.SCRIPS["scrip_sale_has_receipts"],
                details={"code": "scrip_sale_has_receipts"},
            )
        ensure_version(expected_version, scrip.version)
        before = _snapshot(scrip)
        movement.reversed_at = clock.now()
        movement.reversal_reason = reason
        await self._r.scrips.flush()
        await self._apply_totals(scrip)
        scrip.version += 1
        scrip.updated_by = self._ctx.actor_id
        await self._r.scrips.flush()
        changes = changes_between(before, _snapshot(scrip))
        changes["reversed_movement"] = {"from": None, "to": str(movement.id)}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=copy.SCRIPS["reversed"].format(
                number=scrip.number,
                kind=copy.SCRIP_MOVEMENT_LABELS[movement.kind].lower(),
                amount=fmt(movement.amount, scrip.currency),
                reason=reason,
            )[:500],
            changes=changes,
        )
        await self._event(
            scrip,
            "scrip.movement_reversed",
            movement_id=str(movement.id),
            movement_kind=movement.kind,
        )
        return await self._fresh(scrip)

    # ---------------------------------------------------------------- sale payments (#868)

    async def _check_sale(self, data: ScripTransfer, on: date) -> date:
        """The buyer exists and the payment isn't due before the sale; returns the due date."""
        if data.buyer_party_id is not None and not await self._r.scrips.party_exists(
            data.buyer_party_id
        ):
            raise _unprocessable("party_not_found")
        due = data.payment_due_on or on
        if due < on:
            raise _unprocessable("payment_due_before_sale")
        return due

    async def _sale(
        self, scrip_id: uuid.UUID, movement_id: uuid.UUID
    ) -> tuple[Scrip, ScripMovement]:
        scrip = await self._writable(scrip_id)
        movement = await self._r.scrips.movement(scrip.id, movement_id, lock=True)
        if movement is None:
            raise NotFoundError(copy.SCRIPS["movement_not_found"])
        if movement.kind != ScripMovementKind.TRANSFER.value:
            raise _unprocessable("not_a_sale")
        return scrip, movement

    async def record_receipt(
        self,
        scrip_id: uuid.UUID,
        movement_id: uuid.UUID,
        data: ScripSaleReceiptCreate,
        *,
        expected_version: int,
    ) -> ScripRead:
        """Money received for a sale, optionally matched to a bank receipt in Payments (which
        then holds that much of it: it can't also be applied to an invoice)."""
        scrip, movement = await self._sale(scrip_id, movement_id)
        if movement.reversed_at is not None:
            raise ConflictError(
                copy.SCRIPS["movement_reversed"], details={"code": "movement_reversed"}
            )
        ensure_version(expected_version, scrip.version)
        assert movement.price is not None
        today = tenant_today(await self._tenant())
        received_on = data.received_on or today
        if received_on > today:
            raise _unprocessable("receipt_date_future")
        self._check_amount(data.amount, scrip.currency)
        left = movement.price - movement.received_amount
        if data.amount > left:
            raise _unprocessable(
                "exceeds_sale_outstanding", outstanding=fmt(max(left, ZERO), scrip.currency)
            )
        payment = None
        if data.payment_id is not None:
            payment = await self._r.scrips.payment(data.payment_id, lock=True)
            if payment is None:
                raise _unprocessable("payment_not_found")
            if payment.currency != scrip.currency:
                raise _unprocessable(
                    "payment_currency_mismatch", currency=scrip.currency, other=payment.currency
                )
            room = payment.amount - payment.allocated_amount
            if data.amount > room:
                raise _unprocessable(
                    "exceeds_payment_available", available=fmt(room, payment.currency)
                )
        before = _sale_snapshot(movement)
        scrip_before = _snapshot(scrip)
        receipt = await self._r.scrips.add_receipt(
            ScripSaleReceipt(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                scrip_id=scrip.id,
                movement_id=movement.id,
                amount=data.amount,
                received_on=received_on,
                payment_id=data.payment_id,
                reference=data.reference,
                created_by=self._ctx.actor_id,
            )
        )
        await self._resettle(movement, scrip)
        allocated_before = payment.allocated_amount if payment is not None else ZERO
        if payment is not None:
            payment.allocated_amount += data.amount
            payment.status = payment_status(payment).value
            payment.version += 1
            payment.updated_by = self._ctx.actor_id
        scrip.version += 1
        scrip.updated_by = self._ctx.actor_id
        await self._r.scrips.flush()
        changes = changes_between(scrip_before, _snapshot(scrip))
        changes.update(changes_between(before, _sale_snapshot(movement)))
        changes["receipt"] = {"from": None, "to": str(receipt.id)}
        changes["receipt_amount"] = {"from": None, "to": f"{data.amount.normalize():f}"}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=copy.SCRIPS["sale_payment_recorded"].format(
                number=scrip.number,
                amount=fmt(data.amount, scrip.currency),
                counterparty=movement.counterparty,
            )[:500],
            changes=changes,
        )
        if payment is not None:
            await self._payment_audit(
                payment,
                allocated_before,
                scrip,
                receipt,
                summary=copy.SCRIPS["payment_used_for_scrip_sale"].format(
                    amount=fmt(data.amount, scrip.currency), number=scrip.number
                ),
            )
        await self._event(
            scrip,
            "scrip.sale_payment_recorded",
            movement_id=str(movement.id),
            receipt_id=str(receipt.id),
            payment_status=movement.payment_status,
        )
        return await self._fresh(scrip)

    async def reverse_receipt(
        self,
        scrip_id: uuid.UUID,
        movement_id: uuid.UUID,
        receipt_id: uuid.UUID,
        *,
        reason: str,
        expected_version: int,
    ) -> ScripRead:
        """Undo a receipt entered by mistake: it stays listed with the reason, the sale's
        totals come back and a matched bank receipt gets its amount back."""
        reason = reason.strip()
        if not reason:
            raise _unprocessable("reversal_reason")
        scrip, movement = await self._sale(scrip_id, movement_id)
        receipt = await self._r.scrips.receipt(movement.id, receipt_id, lock=True)
        if receipt is None:
            raise NotFoundError(copy.SCRIPS["receipt_not_found"])
        if receipt.reversed_at is not None:
            raise ConflictError(
                copy.SCRIPS["receipt_reversed"], details={"code": "receipt_reversed"}
            )
        ensure_version(expected_version, scrip.version)
        payment = None
        if receipt.payment_id is not None:
            payment = await self._r.scrips.payment(receipt.payment_id, lock=True)
            assert payment is not None  # FK RESTRICT
        before = _sale_snapshot(movement)
        scrip_before = _snapshot(scrip)
        receipt.reversed_at = clock.now()
        receipt.reversal_reason = reason
        await self._r.scrips.flush()
        await self._resettle(movement, scrip)
        allocated_before = payment.allocated_amount if payment is not None else ZERO
        if payment is not None:
            payment.allocated_amount -= receipt.amount
            payment.status = payment_status(payment).value
            payment.version += 1
            payment.updated_by = self._ctx.actor_id
        scrip.version += 1
        scrip.updated_by = self._ctx.actor_id
        await self._r.scrips.flush()
        changes = changes_between(scrip_before, _snapshot(scrip))
        changes.update(changes_between(before, _sale_snapshot(movement)))
        changes["reversed_receipt"] = {"from": None, "to": str(receipt.id)}
        changes["receipt_amount"] = {"from": f"{receipt.amount.normalize():f}", "to": None}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=copy.SCRIPS["sale_payment_reversed"].format(
                number=scrip.number,
                amount=fmt(receipt.amount, scrip.currency),
                counterparty=movement.counterparty,
                reason=reason,
            )[:500],
            changes=changes,
        )
        if payment is not None:
            await self._payment_audit(
                payment,
                allocated_before,
                scrip,
                receipt,
                summary=copy.SCRIPS["payment_released_from_scrip_sale"].format(
                    amount=fmt(receipt.amount, scrip.currency),
                    number=scrip.number,
                    reason=reason,
                )[:300],
            )
        await self._event(
            scrip,
            "scrip.sale_payment_reversed",
            movement_id=str(movement.id),
            receipt_id=str(receipt.id),
            payment_status=movement.payment_status,
        )
        return await self._fresh(scrip)

    async def _resettle(self, movement: ScripMovement, scrip: Scrip) -> None:
        """`received_amount` and `payment_status` from the live receipts (never incremented in
        place). Once a receipt is recorded a sale stays tracked, with a due date."""
        assert movement.price is not None
        receipts = (await self._r.scrips.receipts([scrip.id])).get(movement.id, [])
        received = sum((r.amount for r in scrip_sales.live(receipts)), ZERO)
        tracked = bool(receipts) or movement.payment_status != ScripSalePaymentStatus.NOT_TRACKED
        movement.received_amount = received
        movement.payment_status = scrip_sales.sale_payment_status(
            movement.price, received, tracked=tracked
        ).value
        if tracked and movement.payment_due_on is None:
            movement.payment_due_on = movement.on
        await self._r.scrips.flush()

    async def _payment_audit(
        self,
        payment: Any,
        allocated_before: Decimal,
        scrip: Scrip,
        receipt: ScripSaleReceipt,
        *,
        summary: str,
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=PAYMENT,
            subject_id=payment.id,
            summary=summary[:500],
            changes={
                "allocated_amount": {
                    "from": f"{allocated_before:f}",
                    "to": f"{payment.allocated_amount:f}",
                },
                "scrip_id": str(scrip.id),
                "receipt_id": str(receipt.id),
            },
        )

    # ---------------------------------------------------------------- write helpers

    async def _writable(self, scrip_id: uuid.UUID) -> Scrip:
        scrip = await self._r.scrips.get_one(scrip_id, lock=True)
        if scrip is None:
            raise NotFoundError(copy.SCRIPS["not_found"])
        return scrip

    async def _movable(self, scrip_id: uuid.UUID, on: date | None) -> tuple[Scrip, date]:
        """A scrip with a balance to move, and the movement's date (default today in the
        workspace's zone). A used or transferred scrip is closed (409 `scrip_closed`), and so is
        an expired one for a movement dated on or after its expiry (one dated before is recorded
        late), before the version is compared: a repeated request with an old ETag still gets the
        meaningful answer."""
        scrip = await self._writable(scrip_id)
        today = tenant_today(await self._tenant())
        day = on or today
        closed = ScripStatus(scrip.status) in CLOSED_SCRIP_STATUSES or scrip.balance_amount <= 0
        # Lapsed once the expiry date has come in the workspace's zone, even before the expiry
        # timer has run (it fires at local midnight; a worker can be late).
        expired = ScripStatus(scrip.status) is ScripStatus.EXPIRED or today >= scrip.expires_on
        lapsed = expired and day >= scrip.expires_on
        if closed or lapsed:
            raise _closed(scrip)
        return scrip, day

    @staticmethod
    def _check_date(scrip: Scrip, day: date) -> None:
        """Credit moves between the issue date and the day before expiry."""
        if day < scrip.issued_on or day >= scrip.expires_on:
            raise _unprocessable(
                "scrip_movement_date",
                issued=_date(scrip.issued_on),
                expires=_date(scrip.expires_on),
            )

    def _check_movement(self, scrip: Scrip, amount: Decimal) -> None:
        self._check_amount(amount, scrip.currency)
        if amount > scrip.balance_amount:
            raise _unprocessable(
                "exceeds_scrip_balance", balance=fmt(scrip.balance_amount, scrip.currency)
            )

    async def _moved(
        self, scrip: Scrip, movement: ScripMovement, event: str, summary: str
    ) -> ScripRead:
        before = _snapshot(scrip)
        await self._apply_totals(scrip)
        scrip.version += 1
        scrip.updated_by = self._ctx.actor_id
        await self._r.scrips.flush()
        changes = changes_between(before, _snapshot(scrip))
        changes["movement"] = {"from": None, "to": str(movement.id)}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=scrip.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._event(scrip, event, movement_id=str(movement.id), on=movement.on.isoformat())
        return await self._fresh(scrip)

    async def _recomputed(self, scrip: Scrip, today: date) -> ScripStatus:
        live = [
            m
            for m in (await self._r.scrips.movements([scrip.id])).get(scrip.id, [])
            if not m.reversed_at
        ]
        return scrip_status(
            face_value=scrip.face_value,
            balance=scrip.balance_amount,
            last_kind=ScripMovementKind(live[-1].kind) if live else None,
            expires_on=scrip.expires_on,
            today=today,
        )

    async def _apply_totals(self, scrip: Scrip) -> None:
        """Totals, balance and status from the live movements (never incremented in place, so a
        reversal restores them exactly). A scrip the expiry timer has marked `expired` stays
        expired while a balance is left: only a new expiry date (`update`) brings it back."""
        was_expired = ScripStatus(scrip.status) is ScripStatus.EXPIRED
        movements = (await self._r.scrips.movements([scrip.id])).get(scrip.id, [])
        live = [m for m in movements if m.reversed_at is None]
        utilised = sum((m.amount for m in live if m.kind == ScripMovementKind.UTILISE.value), ZERO)
        transferred = sum(
            (m.amount for m in live if m.kind == ScripMovementKind.TRANSFER.value), ZERO
        )
        scrip.utilised_amount = utilised
        scrip.transferred_amount = transferred
        scrip.balance_amount = scrip.face_value - utilised - transferred
        status = scrip_status(
            face_value=scrip.face_value,
            balance=scrip.balance_amount,
            last_kind=ScripMovementKind(live[-1].kind) if live else None,
            expires_on=scrip.expires_on,
            today=tenant_today(await self._tenant()),
        )
        if was_expired and scrip.balance_amount > 0:
            status = ScripStatus.EXPIRED
        scrip.status = status.value

    async def _schedule(self, scrip: Scrip, today: date, *, moved: bool) -> None:
        """One timer per reminder (60 and 15 days before) and one on the expiry date, keyed
        `scrip:<id>:expiry:<n>`. Dates already past aren't scheduled (a pending one is
        cancelled). When the expiry date moved, a timer that already fired is armed again for
        the new date: its reminder belongs to the date. Timers fire at local midnight
        (`timer_due_at`)."""
        zone = tenant_zone(await self._tenant())
        for days in SCRIP_EXPIRY_OFFSETS:
            key = scrip_timer_key(scrip.id, days)
            day = scrip.expires_on - timedelta(days=days)
            due = timer_due_at(scrip.expires_on, days, zone)
            payload = {"expires_on": scrip.expires_on.isoformat(), "days_before": days}
            if day < today or (days == 0 and day <= today):
                if moved:
                    await self._r.scrips.cancel_timer(key)
                continue
            if moved and await self._r.scrips.rearm_timer(key, due_at=due, payload=payload):
                continue
            await self._r.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=SCRIP_EXPIRY_TIMER,
                subject_type=SUBJECT,
                subject_id=scrip.id,
                due_at=due,
                payload=payload,
                dedupe_key=key,
            )

    async def _event(self, scrip: Scrip, type_: str, **extra: Any) -> None:
        await emit_event(self._ctx, self._r.events, scrip, type_, **extra)

    # ================================================================ reads

    async def get(self, scrip_id: uuid.UUID) -> ScripRead:
        scrip = await self._r.scrips.get_one(scrip_id)
        if scrip is None:
            raise NotFoundError(copy.SCRIPS["not_found"])
        (read,) = await self._reads([scrip])
        return read

    async def list(
        self,
        *,
        statuses: Sequence[ScripStatus] | None,
        programme_code: str | None,
        expiring_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[ScripRead]:
        rows, next_cursor = await self._r.scrips.search(
            statuses=[s.value for s in statuses] if statuses else None,
            programme_code=programme_code.strip().upper() if programme_code else None,
            expiring_before=expiring_before,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def sales(
        self,
        *,
        statuses: Sequence[ScripSalePaymentStatus] | None,
        buyer_party_id: uuid.UUID | None,
        due_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[ScripSaleRead]:
        """Live sales of live scrips, due soonest first. A sale recorded before payments were
        tracked is listed only when `not_tracked` is asked for."""
        wanted = statuses or [
            ScripSalePaymentStatus.UNPAID,
            ScripSalePaymentStatus.PART_PAID,
            ScripSalePaymentStatus.PAID,
        ]
        rows, next_cursor = await self._r.scrips.sales(
            statuses=[s.value for s in wanted],
            buyer_party_id=buyer_party_id,
            due_before=due_before,
            cursor=cursor,
            limit=limit,
        )
        today = tenant_today(await self._tenant())
        pack = pack_for(await self._tenant())
        items = []
        for movement, scrip in rows:
            program = pack.incentive_program(scrip.programme_code)
            name = short_name(program) if program is not None else scrip.programme_code
            items.append(scrip_sales.sale_read(movement, scrip, name, today))
        return Page(items=items, next_cursor=next_cursor)

    async def summary(
        self,
        *,
        issued_from: date | None,
        issued_to: date | None,
        programme_code: str | None,
    ) -> ScripSummary:
        """Scrips issued, used, sold and lapsed with what the sales fetched, per programme and
        currency, over live scrips."""
        totals, sales, received = await self._r.scrips.summary_rows(
            issued_from=issued_from,
            issued_to=issued_to,
            programme_code=programme_code.strip().upper() if programme_code else None,
        )
        pack = pack_for(await self._tenant())

        def name(code: str) -> str:
            program = pack.incentive_program(code)
            return short_name(program) if program is not None else code

        return ScripSummary(
            as_of=tenant_today(await self._tenant()),
            issued_from=issued_from,
            issued_to=issued_to,
            lines=scrip_sales.summary_lines(totals, sales, received, name),
        )

    async def _fresh(self, scrip: Scrip) -> ScripRead:
        await self._r.scrips.flush()
        await self._r.scrips.refresh(scrip)
        (read,) = await self._reads([scrip])
        return read

    async def _reads(self, rows: Sequence[Scrip]) -> builtins.list[ScripRead]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        movements = await self._r.scrips.movements(ids)
        receipts = await self._r.scrips.receipts(ids)
        links = await self._r.scrips.links(ids)
        pack = pack_for(await self._tenant())
        out: builtins.list[ScripRead] = []
        for r in rows:
            program = pack.incentive_program(r.programme_code)
            name = short_name(program) if program is not None else r.programme_code
            out.append(_read(r, name, movements.get(r.id, []), links.get(r.id, []), receipts))
        return out


async def emit_event(
    ctx: TenantContext, events: EventRepository, scrip: Scrip, type_: str, **extra: Any
) -> None:
    # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
    await events.append(
        ctx,
        type=type_,
        subject_type=SUBJECT,
        subject_id=scrip.id,
        payload={
            "label": copy.SCRIP_EVENTS[type_],
            "number": scrip.number,
            "programme_code": scrip.programme_code,
            "status": scrip.status,
            **extra,
        },
    )


def _sale_snapshot(m: ScripMovement) -> dict[str, Any]:
    """The audited part of a sale: what was received and whether it is paid."""
    return {
        "received_amount": f"{m.received_amount.normalize():f}",
        "payment_status": m.payment_status,
        "payment_due_on": m.payment_due_on.isoformat() if m.payment_due_on else None,
    }


def _movement(m: ScripMovement, receipts: Sequence[ScripSaleReceipt] = ()) -> ScripMovementRead:
    sale: dict[str, Any] = {}
    if m.kind == ScripMovementKind.TRANSFER.value and m.price is not None:
        status = ScripSalePaymentStatus(m.payment_status) if m.payment_status else None
        sale = {
            "buyer_party_id": m.buyer_party_id,
            "discount_pct": scrip_sales.discount_pct(m.amount, m.price),
            "payment_due_on": m.payment_due_on,
            "received_amount": m.received_amount,
            "outstanding_amount": (
                scrip_sales.outstanding(m.price, m.received_amount, status)
                if status is not None
                else None
            ),
            "payment_status": status,
            "payment_status_label": (
                copy_sales.SCRIP_SALE_PAYMENT_STATUS_LABELS[status.value]
                if status is not None
                else None
            ),
            "receipts": [scrip_sales.receipt_read(r) for r in receipts],
        }
    return ScripMovementRead(
        **sale,
        id=m.id,
        kind=ScripMovementKind(m.kind),
        kind_label=copy.SCRIP_MOVEMENT_LABELS[m.kind],
        amount=m.amount,
        on=m.on,
        reference=m.reference,
        customs_declaration_id=m.customs_declaration_id,
        counterparty=m.counterparty,
        price=m.price,
        discount=m.amount - m.price if m.price is not None else None,
        created_at=m.created_at,
        created_by=m.created_by,
        reversed_at=m.reversed_at,
        reversal_reason=m.reversal_reason,
    )


def _read(
    s: Scrip,
    programme_name: str,
    movements: Sequence[ScripMovement],
    links: Sequence[tuple[uuid.UUID, Decimal | None]],
    receipts: Mapping[uuid.UUID, Sequence[ScripSaleReceipt]] | None = None,
) -> ScripRead:
    credited = [amount for _, amount in links if amount is not None]
    discount = sum(
        (
            m.amount - (m.price or ZERO)
            for m in movements
            if m.reversed_at is None and m.kind == ScripMovementKind.TRANSFER.value
        ),
        ZERO,
    )
    return ScripRead(
        id=s.id,
        number=s.number,
        pack_code=s.pack_code,
        programme_code=s.programme_code,
        programme_name=programme_name,
        currency=s.currency,
        face_value=s.face_value,
        issued_on=s.issued_on,
        expires_on=s.expires_on,
        utilised_amount=s.utilised_amount,
        transferred_amount=s.transferred_amount,
        balance_amount=s.balance_amount,
        status=ScripStatus(s.status),
        status_label=copy.SCRIP_STATUS_LABELS[s.status],
        incentive_ids=[claim_id for claim_id, _ in links],
        credited_total=sum(credited, ZERO) if links else None,
        movements=[_movement(m, (receipts or {}).get(m.id, ())) for m in movements],
        transfer_discount=discount,
        notes=s.notes,
        amounts_visible=True,
        version=s.version,
        created_at=s.created_at,
        sale_outstanding=scrip_sales.sale_outstanding(movements),
    )
