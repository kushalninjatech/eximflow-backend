"""The bank's answer to a bank-charge dispute (#876, RCP-01, ADR 0701 §"#876"): finance records
what the bank answered on a receipt, `refunded` (an amount in the receipt's currency, at most its
bank charges) or `declined`. One live answer per receipt; answers are immutable (archive one with
`If-Match`, then record a new one). Every write has an audit row and an event.

Money at risk reads the live answer: the receipt is no longer listed as a bank overcharge, and its
row resolves `recovered` (the refund, capped at the overcharge) or `lost`."""

from __future__ import annotations

import builtins
import uuid

from app.core import clock
from app.core.constants import AuditAction
from app.core.copy.bank_charge_disputes import BANK_CHARGE_DISPUTE
from app.core.copy.base import PAYMENTS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.money_at_risk_constants import BANK_CHARGE_DISPUTE_SUBJECT, ChargeDisputeOutcome
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.bank_charge_dispute import BankChargeDispute
from app.models.payments import PaymentReceived
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_charge_dispute import (
    BankChargeDisputeRepository,
    LiveDisputeExistsError,
)
from app.repositories.payments import PaymentRepository
from app.schemas.bank_charge_dispute import BankChargeDisputeCreate, BankChargeDisputeRead
from app.services.alerts.sources.money import day_text
from app.services.payments.money import fits_minor_unit, fmt
from app.services.record_support import ensure_can_see_archived


def _exists() -> ConflictError:
    return ConflictError(BANK_CHARGE_DISPUTE["dispute_exists"], details={"code": "dispute_exists"})


class BankChargeDisputeService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        permissions: frozenset[Permission],
        disputes: BankChargeDisputeRepository,
        payments: PaymentRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._permissions = permissions
        self._disputes = disputes
        self._payments = payments
        self._audit = audit
        self._events = events

    async def list(
        self, payment_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[BankChargeDisputeRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._payment(payment_id)
        rows = await self._disputes.for_payment(payment_id, include_archived=include_archived)
        return [BankChargeDisputeRead.model_validate(r) for r in rows]

    async def create(
        self, payment_id: uuid.UUID, data: BankChargeDisputeCreate
    ) -> BankChargeDisputeRead:
        payment = await self._payment(payment_id)
        charges = payment.bank_charges
        if charges is None or charges <= 0:
            raise ConflictError(
                BANK_CHARGE_DISPUTE["no_bank_charges"], details={"code": "no_bank_charges"}
            )
        refunded = data.refunded_amount if data.outcome is ChargeDisputeOutcome.REFUNDED else None
        if refunded is not None and refunded > charges:
            raise ConflictError(
                BANK_CHARGE_DISPUTE["refund_above_charges"],
                details={"code": "refund_above_charges"},
            )
        if refunded is not None and not fits_minor_unit(refunded, payment.currency):
            raise UnprocessableError(
                BANK_CHARGE_DISPUTE["amount_precision"].format(currency=payment.currency),
                details={"code": "amount_precision"},
            )
        if await self._disputes.live_for_payment(payment_id) is not None:
            raise _exists()
        try:
            row = await self._disputes.add_live(
                BankChargeDispute(
                    tenant_id=self._ctx.tenant_id,
                    payment_id=payment_id,
                    outcome=data.outcome.value,
                    currency=payment.currency,
                    refunded_amount=refunded,
                    answered_on=data.answered_on,
                    bank_reference=data.bank_reference,
                    notes=data.notes,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        except LiveDisputeExistsError:
            raise _exists() from None
        await self._log(row, payment, AuditAction.CREATE, "recorded", data.outcome.value)
        return BankChargeDisputeRead.model_validate(row)

    async def archive(
        self, payment_id: uuid.UUID, dispute_id: uuid.UUID, *, expected_version: int
    ) -> None:
        payment = await self._payment(payment_id)
        row = await self._disputes.get_on_payment(payment_id, dispute_id, lock=True)
        if row is None:
            raise NotFoundError(BANK_CHARGE_DISPUTE["not_found"])
        # Status before version: a repeat with an old ETag gets the meaningful 409.
        if row.archived_at is not None:
            raise ConflictError(
                BANK_CHARGE_DISPUTE["already_archived"], details={"code": "already_archived"}
            )
        ensure_version(expected_version, row.version)
        row.archived_at = clock.now()
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._disputes.flush()
        await self._log(row, payment, AuditAction.DELETE, "archived", "archived")

    async def _payment(self, payment_id: uuid.UUID) -> PaymentReceived:
        """The receipt through the ORM, so a restricted member's entity filter applies."""
        payment = await self._payments.get_one(payment_id)
        if payment is None:
            raise NotFoundError(PAYMENTS["payment_not_found"])
        return payment

    async def _log(
        self,
        row: BankChargeDispute,
        payment: PaymentReceived,
        action: AuditAction,
        event: str,
        summary_key: str,
    ) -> None:
        ref = payment.bank_reference or BANK_CHARGE_DISPUTE["receipt_ref"].format(
            date=day_text(payment.value_date)
        )
        amount = fmt(row.refunded_amount, row.currency) if row.refunded_amount is not None else ""
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=BANK_CHARGE_DISPUTE_SUBJECT,
            subject_id=row.id,
            summary=BANK_CHARGE_DISPUTE[summary_key].format(amount=amount, ref=ref),
        )
        await self._events.append(
            self._ctx,
            type=f"{BANK_CHARGE_DISPUTE_SUBJECT}.{event}",
            subject_type=BANK_CHARGE_DISPUTE_SUBJECT,
            subject_id=row.id,
            payload={
                "payment_id": str(row.payment_id),
                "outcome": row.outcome,
                "currency": row.currency,
                "refunded_amount": (
                    format(row.refunded_amount, "f") if row.refunded_amount is not None else None
                ),
            },
        )
