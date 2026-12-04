"""In-memory accounting provider for tests and local runs (refused outside development/test).

It records every call (`calls`) and keeps the books it was given (`documents`). External ids are
stable: the same document (same idempotency key, else the same local record) always gets the same
id, so a re-sent document is answered with the id it already has and is not booked twice, as a
provider that honours idempotency keys would. `fail_next(error)` makes the next call raise.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal

from app.clients.accounting.base import (
    AccountingContact,
    AccountingCreditNote,
    AccountingDocument,
    AccountingError,
    AccountingInvoice,
    AccountingPayment,
    AccountingValidationError,
    ConnectionRef,
    ExternalAccount,
    ExternalItem,
    ExternalKind,
    ExternalRef,
    ExternalTaxRate,
)
from app.core.accounting_constants import AccountingProviderKey


@dataclass(frozen=True)
class FakeCall:
    method: str
    connection_id: str
    document: AccountingDocument | ExternalRef | None = None
    reason: str | None = None


def _default_accounts() -> list[ExternalAccount]:
    return [
        ExternalAccount("acc-200", "Sales", "200", "REVENUE"),
        ExternalAccount("acc-260", "Other Revenue", "260", "REVENUE"),
        ExternalAccount("acc-404", "Bank Fees", "404", "EXPENSE"),
        ExternalAccount("acc-090", "Business Bank Account", "090", "BANK"),
    ]


def _default_tax_rates() -> list[ExternalTaxRate]:
    return [ExternalTaxRate("tax-zero", "Zero Rated Exports", Decimal(0))]


def _default_items() -> list[ExternalItem]:
    return [ExternalItem("item-sales", "Sales", "SALES")]


@dataclass
class FakeAccountingProvider:
    name: AccountingProviderKey = AccountingProviderKey.XERO
    accounts: list[ExternalAccount] = field(default_factory=_default_accounts)
    tax_rates: list[ExternalTaxRate] = field(default_factory=_default_tax_rates)
    items: list[ExternalItem] = field(default_factory=_default_items)
    calls: list[FakeCall] = field(default_factory=list)
    # external id -> the document booked under it; voided ids.
    documents: dict[str, AccountingDocument] = field(default_factory=dict)
    voided: dict[str, str] = field(default_factory=dict)
    _failures: list[AccountingError] = field(default_factory=list)

    def fail_next(self, error: AccountingError) -> None:
        self._failures.append(error)

    def _call(
        self,
        method: str,
        conn: ConnectionRef,
        document: AccountingDocument | ExternalRef | None = None,
        reason: str | None = None,
    ) -> None:
        self.calls.append(FakeCall(method, str(conn.connection_id), document, reason))
        if self._failures:
            raise self._failures.pop(0)

    def _id(self, kind: str, key: str) -> str:
        digest = hashlib.sha256(f"{self.name.value}:{kind}:{key}".encode()).hexdigest()[:16]
        return f"{self.name.value}-{kind}-{digest}"

    def _book(self, kind: str, key: str, document: AccountingDocument) -> str:
        external_id = self._id(kind, key)
        self.documents.setdefault(external_id, document)
        return external_id

    async def upsert_contact(self, conn: ConnectionRef, contact: AccountingContact) -> ExternalRef:
        self._call("upsert_contact", conn, contact)
        if contact.existing is not None:
            self.documents[contact.existing.external_id] = contact
            return contact.existing
        external_id = self._book(ExternalKind.CONTACT, str(contact.local_id), contact)
        return ExternalRef(ExternalKind.CONTACT, external_id, contact.name)

    async def create_invoice(self, conn: ConnectionRef, invoice: AccountingInvoice) -> ExternalRef:
        self._call("create_invoice", conn, invoice)
        key = invoice.idempotency_key or str(invoice.local_id)
        external_id = self._book(ExternalKind.INVOICE, key, invoice)
        return ExternalRef(ExternalKind.INVOICE, external_id, invoice.number)

    async def create_credit_note(
        self, conn: ConnectionRef, note: AccountingCreditNote
    ) -> ExternalRef:
        self._call("create_credit_note", conn, note)
        key = note.idempotency_key or str(note.local_id)
        external_id = self._book(ExternalKind.CREDIT_NOTE, key, note)
        return ExternalRef(ExternalKind.CREDIT_NOTE, external_id, note.number)

    async def record_payment(self, conn: ConnectionRef, payment: AccountingPayment) -> ExternalRef:
        self._call("record_payment", conn, payment)
        if payment.invoice.external_id not in self.documents:
            raise AccountingValidationError("The invoice this payment is for doesn't exist.")
        key = payment.idempotency_key or str(payment.local_id)
        external_id = self._book(ExternalKind.PAYMENT, key, payment)
        return ExternalRef(ExternalKind.PAYMENT, external_id, payment.reference)

    async def void_document(self, conn: ConnectionRef, ref: ExternalRef, reason: str) -> None:
        self._call("void_document", conn, ref, reason)
        if ref.external_id not in self.documents:
            raise AccountingValidationError("That document doesn't exist.")
        self.voided.setdefault(ref.external_id, reason)

    async def list_accounts(self, conn: ConnectionRef) -> list[ExternalAccount]:
        self._call("list_accounts", conn)
        return list(self.accounts)

    async def list_tax_rates(self, conn: ConnectionRef) -> list[ExternalTaxRate]:
        self._call("list_tax_rates", conn)
        return list(self.tax_rates)

    async def list_items(self, conn: ConnectionRef) -> list[ExternalItem]:
        self._call("list_items", conn)
        return list(self.items)
