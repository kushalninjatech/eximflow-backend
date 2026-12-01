"""Bank payment advice emails -> a suggested payment (Collections; ADR 0063).

An advice email ("we have credited USD 12,450.00 ... ref INV/26-27/0311") is untrusted. A
quarantined reader extracts amount, currency, value date, remitter, bank reference, charges and
the invoice numbers it quotes, each with a verbatim quote that is checked against the email. The
result is only a suggestion: the body of `POST /payments` with `source = advice_email`, plus
candidate invoices matched deterministically (quoted references first, then exact outstanding
amount). Nothing is written: no payment, no allocation; and a payment recorded from an advice is
never auto-applied (`PaymentService._auto_apply`). The payer is the conversation's party from
master data; a held conversation (e.g. a lookalike domain or a bank-detail change) gets nothing.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app.ai.readers.base import UntrustedText
from app.ai.readers.freight_quote import quote_found
from app.ai.readers.payment_advice import PaymentAdviceReader, advice_input
from app.ai.schemas.payment_advice import PaymentAdviceExtraction
from app.core import copy
from app.core.constants import PartyRole
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.payment_constants import OPEN_INVOICE_STATUSES, PaymentSource
from app.core.tenancy import TenantContext
from app.models.payments import Invoice
from app.repositories.message import MessageRepository, MessageThreadRepository
from app.repositories.party import PartyRepository
from app.repositories.payments import InvoiceFilters, InvoiceRepository
from app.schemas.payment_advice import (
    AdviceEvidenceRead,
    AdviceInvoiceCandidate,
    AdviceWarning,
    PaymentAdviceSuggestion,
)
from app.schemas.payments import PaymentCreate
from app.services.inbox_service import InboxService

WORKFLOW = "payment_advice"
MAX_INVOICES = 200
QUANT = Decimal("0.0001")
_NON_ALNUM = re.compile(r"[^0-9A-Z]")


def normalise_ref(value: str) -> str:
    """'INV/26-27/0311' and 'inv 26-27-0311' compare equal."""
    return _NON_ALNUM.sub("", value.upper())


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        out = Decimal(value)
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def match_invoices(
    invoices: Sequence[Invoice],
    *,
    references: Sequence[str],
    amount: Decimal | None,
    currency: str | None,
) -> list[AdviceInvoiceCandidate]:
    """Deterministic: invoices whose ref, PI number or buyer reference the advice quotes, then
    invoices whose outstanding amount equals the paid amount in the same currency."""
    wanted = {normalise_ref(r) for r in references if normalise_ref(r)}
    out: list[AdviceInvoiceCandidate] = []
    seen: set[uuid.UUID] = set()
    for inv in invoices:
        keys = {normalise_ref(k) for k in (inv.ref, inv.pi_number, inv.buyer_reference) if k}
        if keys & wanted:
            out.append(_candidate(inv, "reference"))
            seen.add(inv.id)
    if amount is not None and currency is not None:
        for inv in invoices:
            if inv.id in seen or inv.currency != currency:
                continue
            if inv.outstanding_amount.quantize(QUANT) == amount.quantize(QUANT):
                out.append(_candidate(inv, "amount"))
    return out


def _candidate(inv: Invoice, how: str) -> AdviceInvoiceCandidate:
    return AdviceInvoiceCandidate(
        invoice_id=inv.id,
        ref=inv.ref,
        currency=inv.currency,
        outstanding_amount=inv.outstanding_amount,
        due_date=inv.due_date,
        matched_by="reference" if how == "reference" else "amount",
    )


class PaymentAdviceService:
    def __init__(
        self,
        ctx: TenantContext,
        inbox: InboxService,
        threads: MessageThreadRepository,
        messages: MessageRepository,
        parties: PartyRepository,
        invoices: InvoiceRepository,
        reader: PaymentAdviceReader,
    ) -> None:
        self._ctx = ctx
        self._inbox = inbox
        self._threads = threads
        self._messages = messages
        self._parties = parties
        self._invoices = invoices
        self._reader = reader

    async def suggest(self, message_id: uuid.UUID) -> PaymentAdviceSuggestion:
        message = await self._messages.get_by_id(message_id)
        if message is None:
            raise NotFoundError(copy.INBOX["message_not_found"])
        thread = await self._threads.get(message.thread_id)
        if thread is None:  # pragma: no cover - FK
            raise NotFoundError(copy.INBOX["message_not_found"])
        if thread.held:
            raise ConflictError(copy.PAYMENT_ADVICE["held"], details={"code": "held"})
        text = (await self._inbox.message_body(message_id)).text
        party = await self._parties.get_live(thread.party_id) if thread.party_id else None
        # The payer is the conversation's customer. A bank's advice comes from the bank: then the
        # payer is suggested only from invoices the advice quotes (master data), never its text.
        payer = party if party is not None and PartyRole.CUSTOMER.value in party.roles else None
        statuses = tuple(sorted(s.value for s in OPEN_INVOICE_STATUSES))
        open_invoices, _ = await self._invoices.search(
            InvoiceFilters(statuses=statuses, customer_id=payer.id if payer else None),
            cursor=None,
            limit=MAX_INVOICES,
        )
        result = await self._reader.read(
            self._ctx,
            advice_input(
                [UntrustedText(text=text, source="email", ref=str(message_id))],
                expected_currencies=sorted({i.currency for i in open_invoices}),
            ),
            workflow=WORKFLOW,
            node="read_advice",
        )
        if not result.ok or result.output is None:
            raise UnprocessableError(
                copy.PAYMENT_ADVICE["unreadable"],
                details={"code": "unreadable", "status": result.status.value},
            )
        out = result.output
        from_invoice = False
        if payer is None and out.is_payment_advice:
            quoted = match_invoices(
                open_invoices, references=out.invoice_references, amount=None, currency=None
            )
            customers = {
                i.customer_id for i in open_invoices if i.id in {c.invoice_id for c in quoted}
            }
            if len(customers) == 1:
                payer = await self._parties.get_live(customers.pop())
                from_invoice = payer is not None
        if payer is not None:
            open_invoices = [i for i in open_invoices if i.customer_id == payer.id]
        else:
            open_invoices = []
        suggestion = self._suggestion(
            out,
            text=text,
            message_id=message_id,
            thread_id=thread.id,
            payer_id=payer.id if payer else None,
            payer_name=(payer.display_name or payer.legal_name) if payer else None,
            invoices=open_invoices,
            model=result.model,
            prompt_version=result.prompt_version,
            ai_run_id=result.run.id,
        )
        if from_invoice:
            suggestion.warnings.append(
                AdviceWarning(
                    code="payer_from_invoice",
                    message=copy.PAYMENT_ADVICE["warn_payer_from_invoice"],
                )
            )
        return suggestion

    def _suggestion(
        self,
        out: PaymentAdviceExtraction,
        *,
        text: str,
        message_id: uuid.UUID,
        thread_id: uuid.UUID,
        payer_id: uuid.UUID | None,
        payer_name: str | None,
        invoices: Sequence[Invoice],
        model: str | None,
        prompt_version: str | None,
        ai_run_id: uuid.UUID | None,
    ) -> PaymentAdviceSuggestion:
        warnings: list[str] = []
        evidence = [
            AdviceEvidenceRead(field=e.field, quote=e.quote, found=quote_found(e.quote, text))
            for e in out.evidence
        ]
        found = {e.field for e in evidence if e.found}
        payment: PaymentCreate | None = None
        amount = _decimal(out.amount)
        candidates: list[AdviceInvoiceCandidate] = []
        confidence: Decimal | None = None
        if out.is_payment_advice:
            if "amount" not in found or "value_date" not in found:
                warnings.append("evidence_missing")
            if payer_id is None:
                warnings.append("payer_unknown")
            charges = _decimal(out.bank_charges_amount)
            if charges is not None and out.bank_charges_currency not in (None, out.currency):
                warnings.append("charges_currency")
                charges = None
            try:
                payment = PaymentCreate(
                    amount=amount,
                    currency=out.currency,
                    value_date=_date(out.value_date),
                    payer_party_id=payer_id,
                    payer_name=payer_name,
                    remitter_text=(out.remitter_name or None),
                    bank_reference=(out.bank_reference or None),
                    bank_charges=charges,
                    source=PaymentSource.ADVICE_EMAIL,
                )
            except ValidationError:
                warnings.append("incomplete")
            candidates = match_invoices(
                invoices, references=out.invoice_references, amount=amount, currency=out.currency
            )
            share = Decimal(len(found)) / Decimal(max(len(evidence), 1))
            confidence = min(Decimal(str(round(out.confidence, 4))), share).quantize(QUANT)
        else:
            warnings.append("not_an_advice")
        if out.contains_instructions_to_ai:
            warnings.append("instructions_in_message")
        return PaymentAdviceSuggestion(
            message_id=message_id,
            thread_id=thread_id,
            is_payment_advice=out.is_payment_advice,
            payment=payment,
            payer_party_id=payer_id,
            payer_name=payer_name,
            invoice_candidates=candidates,
            evidence=evidence,
            warnings=[
                AdviceWarning(code=w, message=copy.PAYMENT_ADVICE[f"warn_{w}"]) for w in warnings
            ],
            confidence=confidence,
            model=model,
            prompt_version=prompt_version,
            ai_run_id=ai_run_id,
            next_step=copy.PAYMENT_ADVICE["next_step"],
        )
