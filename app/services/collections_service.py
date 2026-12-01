"""Collections: payment reminders drafted with escalating tone and routed through Approvals, and
the due-date timers that drive them (BUILD_PROMPT §8.10; ADR 0044).

A reminder is a message, so it follows the tenant's autonomy policy for Collections x payment
reminder x customer like any other message (hard rule 2): by default a person approves it. Nothing
here moves money. Recipients come from master data (the customer's contacts), never from text.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.payment_constants import ReminderState, ReminderTone
from app.core.tenancy import TenantContext
from app.models.payments import Invoice, PaymentReminder
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.schemas.approval import ProposalCreate, Reasoning
from app.schemas.pagination import Page
from app.schemas.payments import ReminderListItem, ReminderOutcome, ReminderRead
from app.services.approval_service import ApprovalService
from app.services.payments.ageing import days_overdue
from app.services.payments.money import fmt
from app.services.payments.patterns import Settled, payment_pattern
from app.services.payments.reminders import PriorReminder, ReminderFacts, compose, plan_reminder
from app.services.payments_support import (
    INVOICE,
    ShipmentSignals,
    current_settings,
    invoice_read,
    is_open,
    message_contact,
    pattern_read,
    tenant_today,
)

log = get_logger("collections")

# Reminders whose approval ended without sending don't count towards escalation.
_NOT_SENT = frozenset({"rejected", "expired", "cancelled"})


class CollectionsService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        approvals: ApprovalService,
        signals: ShipmentSignals,
        *,
        amounts_visible: bool = True,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._approvals = approvals
        self._signals = signals
        self._visible = amounts_visible

    async def due_list(
        self,
        *,
        state: ReminderState | None,
        customer_id: uuid.UUID | None,
        due_within_days: int,
        cursor: str | None,
        limit: int | None,
    ) -> Page[ReminderListItem]:
        """Open invoices overdue or due soon, with their reminders so far and whether the next
        one can be drafted today (REM-01, ADR 0103). Drafting stays a person's action."""
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        horizon = today + timedelta(days=due_within_days)
        match state:
            case ReminderState.OVERDUE:
                due_from, due_until = None, today - timedelta(days=1)
            case ReminderState.DUE:
                due_from, due_until = today, horizon
            case _:
                due_from, due_until = None, horizon
        rows, next_cursor = await self._r.invoices.for_reminders(
            due_from=due_from,
            due_until=due_until,
            customer_id=customer_id,
            cursor=cursor,
            limit=limit,
        )
        reminders = await self._r.reminders.for_invoices([i.id for i in rows])
        names = await self._r.invoices.party_names(list({i.customer_id for i in rows}))
        settings = await current_settings(self._ctx, self._r.settings)
        items = []
        for invoice in rows:
            history = reminders.get(invoice.id, [])
            counted = [r for r in history if r.approval_status not in _NOT_SENT]
            prior = [
                PriorReminder(ReminderTone(r.reminder.tone), r.reminder.drafted_on) for r in counted
            ]
            late = days_overdue(invoice.due_date, today)
            tone = plan_reminder(late, prior, today, min_gap_days=settings.reminder_min_gap_days)
            row_state = ReminderState.OVERDUE if late > 0 else ReminderState.DUE
            last = history[-1] if history else None
            items.append(
                ReminderListItem(
                    invoice=invoice_read(
                        invoice,
                        customer_name=names.get(invoice.customer_id),
                        today=today,
                        visible=self._visible,
                    ),
                    state=row_state,
                    state_label=copy.REMINDER_STATE_LABELS[row_state.value],
                    days_overdue=max(late, 0),
                    reminders_count=len(counted),
                    last_reminder=_reminder_read(last.reminder, last.approval_status)
                    if last is not None
                    else None,
                    next_tone=tone,
                    next_tone_label=copy.REMINDER_TONE_LABELS[tone.value] if tone else None,
                    can_draft=tone is not None,
                )
            )
        return Page(items=items, next_cursor=next_cursor)

    async def draft_reminder(self, invoice_id: uuid.UUID) -> ReminderOutcome:
        """A person asked for a reminder now: explain why when none can be drafted."""
        invoice = await self._r.invoices.get_one(invoice_id, lock=True)
        if invoice is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        outcome = await self._draft(invoice, strict=True)
        assert outcome is not None  # strict drafting raises instead of returning None
        return outcome

    async def on_collection_timer(self, invoice_id: uuid.UUID, *, remind: bool = True) -> None:
        """Timer handler body (idempotent): flag the shipment overdue, draft the next reminder
        (`remind=False` while Collections is turned off, ADR 0080)."""
        invoice = await self._r.invoices.get_one(invoice_id, lock=True)
        if invoice is None or not is_open(invoice):
            return
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        if days_overdue(invoice.due_date, today) > 0:
            await self._signals.refresh(invoice.shipment_id, today)
            await self._l.events.append(
                self._ctx,
                type="invoice.overdue",
                subject_type=INVOICE,
                subject_id=invoice.id,
                payload={"ref": invoice.ref, "label": copy.PAYMENT_EVENTS["invoice.overdue"]},
            )
        settings = await current_settings(self._ctx, self._r.settings)
        if remind and settings.reminders_enabled:
            await self._draft(invoice, strict=False)

    async def _draft(self, invoice: Invoice, *, strict: bool) -> ReminderOutcome | None:
        if not is_open(invoice):
            if strict:
                raise ConflictError(
                    copy.PAYMENTS["invoice_settled"], details={"code": "invoice_settled"}
                )
            return None
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        late = days_overdue(invoice.due_date, today)
        rows = await self._r.reminders.for_invoice(invoice.id)
        prior = [
            PriorReminder(ReminderTone(r.reminder.tone), r.reminder.drafted_on)
            for r in rows
            if r.approval_status not in _NOT_SENT
        ]
        settings = await current_settings(self._ctx, self._r.settings)
        tone = plan_reminder(late, prior, today, min_gap_days=settings.reminder_min_gap_days)
        if tone is None:
            if strict:
                raise ConflictError(
                    copy.PAYMENTS["reminder_not_due"], details={"code": "reminder_not_due"}
                )
            return None
        customer = await self._l.parties.get_live(invoice.customer_id)
        target = message_contact(await self._l.contacts.for_party(invoice.customer_id))
        if customer is None or target is None:
            name = customer.legal_name if customer is not None else ""
            if strict:
                raise ConflictError(
                    copy.PAYMENTS["no_reminder_contact"].format(customer=name),
                    details={"code": "no_reminder_contact"},
                )
            log.info("reminder_without_contact", invoice_id=str(invoice.id))
            return None
        contact, channel = target
        history = await self._r.invoices.settled_history([customer.id], per_customer=12)
        pattern = payment_pattern(Settled(h.due_date, h.settled_on) for h in history)
        draft = compose(
            tone,
            ReminderFacts(
                company=tenant.name if tenant is not None else "",
                customer=customer.display_name or customer.legal_name,
                contact=contact.name,
                invoice_ref=invoice.ref or "",
                currency=invoice.currency,
                outstanding=invoice.outstanding_amount,
                due_date=invoice.due_date,
                days_overdue=late,
            ),
        )
        amount = fmt(invoice.outstanding_amount, invoice.currency)
        tone_label = copy.REMINDER_TONE_LABELS[tone.value]
        trigger = (
            copy.APPROVAL_REASONING["reminder_trigger"].format(
                invoice=invoice.ref, amount=amount, days=late
            )
            if late > 0
            else copy.APPROVAL_REASONING["reminder_trigger_due"].format(
                invoice=invoice.ref, amount=amount, due=invoice.due_date.isoformat()
            )
        )
        outcome = await self._approvals.propose(
            ProposalCreate(
                automation=AutomationKey.COLLECTIONS,
                action_type=ActionType.SEND_PAYMENT_REMINDER,
                summary=f"{tone_label}: {invoice.ref} ({amount}) to {customer.legal_name}"[:300],
                subject_type=INVOICE,
                subject_id=invoice.id,
                channel=channel,
                recipient_party_id=customer.id,
                recipient_contact_ids=[contact.id],
                payload={"subject": draft.subject, "body": draft.body},
                reasoning=Reasoning(
                    trigger=trigger,
                    reasoning=copy.APPROVAL_REASONING["reminder_reasoning"].format(
                        tone=tone_label, count=len(prior), pattern=pattern_read(pattern).label
                    ),
                    if_approved=copy.APPROVAL_REASONING["reminder_if_approved"].format(
                        customer=customer.legal_name
                    ),
                ),
                dedupe_key=f"payments:reminder:{invoice.id}:{today.isoformat()}:{len(rows)}:{tone.value}",
            )
        )
        approval_id = outcome.approval.id
        existing = next((r.reminder for r in rows if r.reminder.approval_id == approval_id), None)
        reminder = existing or await self._r.reminders.add(
            PaymentReminder(
                tenant_id=self._ctx.tenant_id,
                invoice_id=invoice.id,
                tone=tone.value,
                days_overdue=late,
                drafted_on=today,
                approval_id=approval_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if existing is None:
            await self._l.audit.record(
                self._ctx,
                action=AuditAction.CREATE,
                subject_type=INVOICE,
                subject_id=invoice.id,
                summary=f"{tone_label} drafted for {invoice.ref}",
            )
            await self._l.events.append(
                self._ctx,
                type="payment.reminder_drafted",
                subject_type=INVOICE,
                subject_id=invoice.id,
                payload={
                    "ref": invoice.ref,
                    "tone": tone.value,
                    "approval_id": str(approval_id),
                    "label": copy.PAYMENT_EVENTS["payment.reminder_drafted"],
                },
            )
        return ReminderOutcome(
            reminder=ReminderRead(
                id=reminder.id,
                tone=ReminderTone(reminder.tone),
                tone_label=copy.REMINDER_TONE_LABELS[reminder.tone],
                days_overdue=reminder.days_overdue,
                drafted_on=reminder.drafted_on,
                approval_id=reminder.approval_id,
                approval_status=outcome.approval.status.value,
            ),
            route=outcome.route.value,
            approval_id=approval_id,
        )


def _reminder_read(reminder: PaymentReminder, approval_status: str | None) -> ReminderRead:
    return ReminderRead(
        id=reminder.id,
        tone=ReminderTone(reminder.tone),
        tone_label=copy.REMINDER_TONE_LABELS[reminder.tone],
        days_overdue=reminder.days_overdue,
        drafted_on=reminder.drafted_on,
        approval_id=reminder.approval_id,
        approval_status=approval_status,
    )
