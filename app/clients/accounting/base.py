"""Accounting provider port (ADR 0004, ADR 0395): Zoho Books, Xero and QuickBooks Online.

EximFlow pushes documents (customers, sales invoices, credit notes, customer payments, voids) and
reads the names a person maps to (accounts, tax rates, items). It never pulls journals: there is
no general ledger here (SCOPE §5). Adapters reach the vendor's own OAuth 2.0 API; they run only in
the worker, through the outbox (hard rule 4), never in a request handler.

Every DTO is a frozen dataclass with `Decimal` money and an ISO 4217 currency. Amounts on lines are
tax-inclusive (`tax_inclusive`): the provider's document total must equal `total`, which is what
the customer owes in EximFlow. A foreign document carries EximFlow's exchange rate
(`exchange_rate` units of `base_currency` per 1 unit of `currency`); the provider's own rate is
never used for our documents.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol

from app.core.accounting_constants import AccountingProviderKey


class AccountingError(Exception):
    """A provider call failed. Messages are safe to log and show (no tokens, no payloads)."""


class AccountingAuthError(AccountingError):
    """The provider refused our credentials (revoked, expired refresh token): reconnect needed."""


class AccountingValidationError(AccountingError):
    """The provider refused the document for good; `str(error)` is a readable reason."""


class AccountingUnavailableError(AccountingError):
    """The provider could not be reached or asked us to slow down: retry later."""


@dataclass(frozen=True)
class ConnectionRef:
    """Which books to write to. `credentials` is the decrypted token blob (or a connected-account
    id); it is kept out of `repr` so it never reaches a log line."""

    connection_id: uuid.UUID
    tenant_id: uuid.UUID
    provider: AccountingProviderKey
    external_org_id: str | None
    credentials: str | None = field(default=None, repr=False)


class ExternalKind:
    """What an `ExternalRef` points at (kept as strings: adapters map them to vendor types)."""

    CONTACT = "contact"
    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"
    PAYMENT = "payment"


@dataclass(frozen=True)
class ExternalRef:
    """A document or contact in the provider's books."""

    kind: str
    external_id: str
    number: str | None = None


@dataclass(frozen=True)
class AccountingAddress:
    lines: tuple[str, ...] = ()
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None  # ISO 3166-1 alpha-2


@dataclass(frozen=True)
class AccountingContact:
    """A customer. `existing` is set when the contact is already in the books (an update)."""

    local_id: uuid.UUID
    name: str
    display_name: str | None
    country: str
    currency: str | None
    email: str | None
    address: AccountingAddress | None
    tax_ids: tuple[tuple[str, str], ...] = ()  # (type, value)
    existing: ExternalRef | None = None
    idempotency_key: str = ""


@dataclass(frozen=True)
class AccountingLine:
    description: str
    quantity: Decimal
    unit: str  # a unit code; a document-level line is one "EA"
    unit_price: Decimal
    account_ref: str  # external account id
    tax_ref: str  # external tax rate id
    item_ref: str | None = None


@dataclass(frozen=True)
class AccountingInvoice:
    """A sales invoice; a debit note goes as one too (`reference` names the original)."""

    local_id: uuid.UUID
    number: str
    contact: ExternalRef
    issue_date: date
    due_date: date
    currency: str
    base_currency: str
    exchange_rate: Decimal | None  # None when `currency` is the base currency
    lines: tuple[AccountingLine, ...]
    total: Decimal
    reference: str | None = None
    tax_inclusive: bool = True
    idempotency_key: str = ""


@dataclass(frozen=True)
class AccountingCreditNote:
    local_id: uuid.UUID
    number: str
    contact: ExternalRef
    note_date: date
    currency: str
    base_currency: str
    exchange_rate: Decimal | None
    lines: tuple[AccountingLine, ...]
    total: Decimal
    applies_to: ExternalRef  # the invoice it credits
    reason: str
    tax_inclusive: bool = True
    idempotency_key: str = ""


@dataclass(frozen=True)
class AccountingPayment:
    """Money received against one invoice (one allocation), in the invoice's currency.
    `bank_charges` is what the bank kept, also in the invoice's currency, to post against
    `bank_charges_account_ref`."""

    local_id: uuid.UUID
    invoice: ExternalRef
    paid_on: date
    currency: str
    base_currency: str
    exchange_rate: Decimal | None
    amount: Decimal
    deposit_account_ref: str
    bank_charges: Decimal = Decimal(0)
    bank_charges_account_ref: str | None = None
    reference: str | None = None
    idempotency_key: str = ""


@dataclass(frozen=True)
class AccountingVoid:
    """Void (or for payments, delete) a document an earlier item created."""

    ref: ExternalRef
    reason: str
    idempotency_key: str = ""


AccountingDocument = (
    AccountingContact
    | AccountingInvoice
    | AccountingCreditNote
    | AccountingPayment
    | AccountingVoid
)


@dataclass(frozen=True)
class ExternalAccount:
    external_id: str
    name: str
    code: str | None = None
    type: str | None = None


@dataclass(frozen=True)
class ExternalTaxRate:
    external_id: str
    name: str
    rate: Decimal | None = None


@dataclass(frozen=True)
class ExternalItem:
    external_id: str
    name: str
    code: str | None = None


class AccountingProvider(Protocol):
    @property
    def name(self) -> AccountingProviderKey: ...

    async def upsert_contact(self, conn: ConnectionRef, contact: AccountingContact) -> ExternalRef:
        """Create the contact, or update `contact.existing`."""
        ...

    async def create_invoice(
        self, conn: ConnectionRef, invoice: AccountingInvoice
    ) -> ExternalRef: ...

    async def create_credit_note(
        self, conn: ConnectionRef, note: AccountingCreditNote
    ) -> ExternalRef: ...

    async def record_payment(
        self, conn: ConnectionRef, payment: AccountingPayment
    ) -> ExternalRef: ...

    async def void_document(self, conn: ConnectionRef, ref: ExternalRef, reason: str) -> None: ...

    async def list_accounts(self, conn: ConnectionRef) -> list[ExternalAccount]: ...

    async def list_tax_rates(self, conn: ConnectionRef) -> list[ExternalTaxRate]: ...

    async def list_items(self, conn: ConnectionRef) -> list[ExternalItem]: ...
