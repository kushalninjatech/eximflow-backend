"""A buyer's statement of account (PTY-03h, ADR 0121 §8): per currency, in date order, with an
opening balance, a running balance and a closing balance.

Debits: issued commercial invoices and debit notes. Credits: credit notes, money that settled an
invoice, bank charges accepted, advances received, money received but not yet matched. Applying an
advance moves it from the advance to the invoice: a debit in the advance's currency and a credit in
the invoice's (one line with both when they are one currency), so every currency's balance is
right. Proforma invoices are requests and never debit the account. The statement shows what is
true now: undone allocations and released advances are left out.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core import copy
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.money_constants import StatementLineKind
from app.core.payment_constants import InvoiceNoteKind
from app.core.tenancy import TenantContext
from app.repositories.money import StatementRepository
from app.repositories.payments import PaymentLookups
from app.schemas.money import Statement, StatementCurrency, StatementLine
from app.services.payments_support import tenant_today

ZERO = Decimal(0)
_ORDER = {kind: n for n, kind in enumerate(StatementLineKind)}


@dataclass(frozen=True)
class Entry:
    on: date
    currency: str
    kind: StatementLineKind
    label: str
    reference: str | None
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    invoice_id: uuid.UUID | None = None
    payment_id: uuid.UUID | None = None
    advance_id: uuid.UUID | None = None
    note_id: uuid.UUID | None = None


def _label(kind: StatementLineKind, ref: str | None) -> str:
    return copy.STATEMENT_LINE_LABELS[kind.value].format(ref=ref or "")


def build(
    entries: list[Entry], *, date_from: date | None, currency: str | None
) -> list[StatementCurrency]:
    """Group per currency, order by date (then kind, reference), open with everything before
    `date_from`, and run the balance. Pure."""
    by_currency: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        if currency is None or e.currency == currency:
            by_currency[e.currency].append(e)
    out: list[StatementCurrency] = []
    for code in sorted(by_currency):
        rows = sorted(
            by_currency[code],
            key=lambda e: (e.on, _ORDER[e.kind], e.reference or "", str(e.invoice_id or "")),
        )
        opening = sum(
            (e.debit - e.credit for e in rows if date_from is not None and e.on < date_from), ZERO
        )
        balance = opening
        lines: list[StatementLine] = []
        debits = credits = ZERO
        for e in rows:
            if date_from is not None and e.on < date_from:
                continue
            balance += e.debit - e.credit
            debits += e.debit
            credits += e.credit
            lines.append(
                StatementLine(
                    date=e.on,
                    kind=e.kind,
                    label=e.label,
                    reference=e.reference,
                    debit=e.debit,
                    credit=e.credit,
                    balance=balance,
                    invoice_id=e.invoice_id,
                    payment_id=e.payment_id,
                    advance_id=e.advance_id,
                    note_id=e.note_id,
                )
            )
        out.append(
            StatementCurrency(
                currency=code,
                opening_balance=opening,
                debits=debits,
                credits=credits,
                closing_balance=balance,
                lines=lines,
            )
        )
    return out


class StatementService:
    def __init__(
        self, ctx: TenantContext, repo: StatementRepository, lookups: PaymentLookups
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._l = lookups

    async def statement(
        self,
        party_id: uuid.UUID,
        *,
        currency: str | None,
        date_from: date | None,
        date_to: date | None,
    ) -> Statement:
        party = await self._l.parties.get(party_id)
        if party is None:
            raise NotFoundError(copy.MONEY["party_not_found"])
        tenant = await self._l.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        until = date_to or today
        if date_from is not None and date_from > until:
            raise UnprocessableError(copy.MONEY["range_order"], details={"code": "range_order"})
        entries = await self._entries(party_id, until)
        return Statement(
            party_id=party.id,
            party_name=party.display_name or party.legal_name,
            as_of=today,
            time_zone=tenant.timezone if tenant is not None else "UTC",
            date_from=date_from,
            date_to=until,
            currencies=build(entries, date_from=date_from, currency=currency),
        )

    async def _entries(self, party_id: uuid.UUID, until: date) -> list[Entry]:
        out: list[Entry] = []
        for i in await self._repo.invoices(party_id, until):
            out.append(
                Entry(
                    i.issue_date,
                    i.currency,
                    StatementLineKind.INVOICE,
                    _label(StatementLineKind.INVOICE, i.ref),
                    i.ref,
                    debit=i.total_amount,
                    invoice_id=i.id,
                )
            )
        for note_row in await self._repo.notes(party_id, until):
            n = note_row.note
            kind = (
                StatementLineKind.DEBIT_NOTE
                if n.kind == InvoiceNoteKind.DEBIT.value
                else StatementLineKind.CREDIT_NOTE
            )
            out.append(
                Entry(
                    n.note_date,
                    n.currency,
                    kind,
                    _label(kind, n.ref),
                    n.ref,
                    debit=n.amount if kind is StatementLineKind.DEBIT_NOTE else ZERO,
                    credit=n.amount if kind is StatementLineKind.CREDIT_NOTE else ZERO,
                    invoice_id=n.invoice_id,
                    note_id=n.id,
                )
            )
        for s in await self._repo.settlements(party_id, until):
            a = s.allocation
            if a.advance_id is None:
                on = s.value_date
                out.append(
                    Entry(
                        on,
                        s.invoice_currency,
                        StatementLineKind.RECEIPT,
                        _label(StatementLineKind.RECEIPT, s.invoice_ref),
                        s.bank_reference,
                        credit=a.invoice_amount,
                        invoice_id=a.invoice_id,
                        payment_id=a.payment_id,
                    )
                )
            else:
                # The application is dated when both the money and the invoice existed.
                received = s.advance_received_on or s.value_date
                on = max(s.invoice_issue_date, received)
                label = _label(StatementLineKind.ADVANCE_APPLIED, s.invoice_ref)
                if s.payment_currency == s.invoice_currency:
                    out.append(
                        Entry(
                            on,
                            s.invoice_currency,
                            StatementLineKind.ADVANCE_APPLIED,
                            label,
                            s.invoice_ref,
                            debit=a.amount,
                            credit=a.invoice_amount,
                            invoice_id=a.invoice_id,
                            payment_id=a.payment_id,
                            advance_id=a.advance_id,
                        )
                    )
                else:
                    out.append(
                        Entry(
                            on,
                            s.payment_currency,
                            StatementLineKind.ADVANCE_APPLIED,
                            label,
                            s.invoice_ref,
                            debit=a.amount,
                            payment_id=a.payment_id,
                            advance_id=a.advance_id,
                        )
                    )
                    out.append(
                        Entry(
                            on,
                            s.invoice_currency,
                            StatementLineKind.ADVANCE_APPLIED,
                            label,
                            s.invoice_ref,
                            credit=a.invoice_amount,
                            invoice_id=a.invoice_id,
                            advance_id=a.advance_id,
                        )
                    )
            if a.bank_charges > 0:
                out.append(
                    Entry(
                        on,
                        s.invoice_currency,
                        StatementLineKind.BANK_CHARGES,
                        _label(StatementLineKind.BANK_CHARGES, s.invoice_ref),
                        s.invoice_ref,
                        credit=a.bank_charges,
                        invoice_id=a.invoice_id,
                        payment_id=a.payment_id,
                    )
                )
        for advance_row in await self._repo.advances(party_id, until):
            adv = advance_row.advance
            out.append(
                Entry(
                    adv.received_on,
                    adv.currency,
                    StatementLineKind.ADVANCE_RECEIVED,
                    _label(StatementLineKind.ADVANCE_RECEIVED, advance_row.order_ref),
                    advance_row.order_ref,
                    credit=adv.amount,
                    payment_id=adv.payment_id,
                    advance_id=adv.id,
                )
            )
        for p in await self._repo.unmatched(party_id, until):
            out.append(
                Entry(
                    p.value_date,
                    p.currency,
                    StatementLineKind.UNMATCHED_RECEIPT,
                    _label(StatementLineKind.UNMATCHED_RECEIPT, None),
                    p.bank_reference,
                    credit=p.amount - p.allocated_amount,
                    payment_id=p.id,
                )
            )
        return out
