"""The accounting sync engine (ADR 0395): what must be in the workspace's books, how each thing is
built, and what the provider answered. On Tally's job model (ADR 0116), for providers we push to.

- `reconcile_*` run from the `accounting.reconcile` timer the domain event that changed the record
  scheduled (the `accounting.sync` hook, as Tally's): they make the record's sync items match it —
  one `create` per issued invoice, issued note and live allocation (the customer's contact first),
  a `void` when a record that reached (or may have reached) the books is cancelled, `cancelled` on
  a create that certainly never did, and nothing for opening-balance imports or records from
  before the connection. Every item has an idempotency key; running twice changes nothing.
- `build` runs when an item is sent: the document comes from the current records and mapping, so
  a retry after a mapping fix sends the fixed document. `prepare` wraps it for the dispatcher: an
  item that can't be built waits with a readable reason naming what is missing.
- `apply_result` records one outcome per item (and flags the connection when the provider
  refuses our sign-in, audited like connecting).

Nothing here calls a provider: the dispatcher (next ticket) sends through the outbox.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingDocument,
    AccountingError,
    AccountingValidationError,
    ExternalRef,
)
from app.core import clock, copy
from app.core.accounting_constants import (
    ACTIVE_CONNECTION_STATUSES,
    BACKOFF_BASE_S,
    BACKOFF_CAP_S,
    DEFAULT_KEY,
    DEFINITE_REFUSALS,
    ERROR_MESSAGE_MAX,
    ITEM_REQUIRED,
    MAX_ATTEMPTS,
    RATE_MAX_AGE_DAYS,
    AccountingProviderKey,
    AccountingSyncStatus,
    AccountKey,
    ConnectionStatus,
    ItemKey,
    MappingKind,
    SyncAction,
    SyncErrorCode,
    SyncRecordType,
)
from app.core.constants import AuditAction
from app.core.delivery import backoff_delay
from app.core.exceptions import ConflictError
from app.core.integration_constants import ImportedSubject
from app.core.logging import get_logger
from app.core.payment_constants import (
    FxRateSource,
    InvoiceKind,
    InvoiceNoteStatus,
    InvoiceStatus,
)
from app.core.tenancy import TenantContext
from app.models.accounting import AccountingConnection, AccountingSyncItem
from app.models.payments import Invoice
from app.repositories.accounting import ALREADY_CONNECTED, AccountingRepositories
from app.repositories.activity import AuditRepository, EventRepository
from app.services.accounting import builders as b
from app.services.accounting.builders import BuildProblemError, LineRefs
from app.services.payments.ageing import RateRow, report_rate

log = get_logger("accounting.engine")

CONTACT = SyncRecordType.CONTACT.value
INVOICE = SyncRecordType.INVOICE.value
CREDIT_NOTE = SyncRecordType.CREDIT_NOTE.value
DEBIT_NOTE = SyncRecordType.DEBIT_NOTE.value
PAYMENT = SyncRecordType.PAYMENT.value
CREATE = SyncAction.CREATE.value
UPDATE = SyncAction.UPDATE.value
VOID = SyncAction.VOID.value
LIVE_INVOICE: Final = frozenset(
    {
        InvoiceStatus.OPEN.value,
        InvoiceStatus.PARTIALLY_PAID.value,
        InvoiceStatus.PAID.value,
        InvoiceStatus.CREDITED.value,
    }
)
_REFUSED: Final = frozenset(c.value for c in DEFINITE_REFUSALS)
# A dependency (the customer's contact, the invoice a note adjusts) not in the books yet.
DEPENDENCY_RETRY = timedelta(seconds=60)
CONNECTION_SUBJECT = "accounting_connection"


class WaitingForError(Exception):
    """The item can't go before another one reaches the books; it stays pending."""

    def __init__(self, dependency: AccountingSyncItem, what: str) -> None:
        super().__init__(str(dependency.id))
        self.dependency = dependency
        self.what = what


class NothingToDoError(Exception):
    """A void whose create never reached the books: the item is cancelled."""


def maybe_in_books(item: AccountingSyncItem) -> bool:
    """Whether the provider may hold `item`'s document. Done or in flight: yes. Never attempted,
    or refused outright on its only attempt: no. Any other attempt may have created it before its
    answer was lost (a timeout after the write), so it counts as there (ADR 0395 §4)."""
    if item.status in (AccountingSyncStatus.DONE.value, AccountingSyncStatus.SENDING.value):
        return True
    if item.status == AccountingSyncStatus.CANCELLED.value or item.attempts == 0:
        return False
    return not (item.attempts == 1 and item.error_code in _REFUSED)


@dataclass(frozen=True)
class SendOutcome:
    """What sending one item through the provider port gave: a reference, or an error."""

    ref: ExternalRef | None = None
    error: AccountingError | None = None

    @classmethod
    def done(cls, ref: ExternalRef | None) -> SendOutcome:
        return cls(ref=ref)

    @classmethod
    def failed(cls, error: AccountingError) -> SendOutcome:
        return cls(error=error)


_random: Callable[[], float] = secrets.SystemRandom().random


class AccountingSyncEngine:
    def __init__(
        self,
        ctx: TenantContext,
        repos: AccountingRepositories,
        *,
        rand: Callable[[], float] = _random,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._rand = rand

    # ============================================================ queueing

    async def connection(self) -> AccountingConnection | None:
        """The workspace's books, while connected (or waiting to be signed in again)."""
        conn = await self._r.connections.active()
        if conn is None or conn.status not in ACTIVE_CONNECTION_STATUSES:
            return None
        return conn

    async def _ensure(
        self,
        conn: AccountingConnection,
        record_type: str,
        record_id: uuid.UUID,
        action: str,
        version: int,
    ) -> AccountingSyncItem:
        item, created = await self._r.items.ensure(
            {
                "tenant_id": self._ctx.tenant_id,
                "provider": conn.provider,
                "record_type": record_type,
                "record_id": record_id,
                "action": action,
                "record_version": max(version, 1),
                "idempotency_key": b.idempotency_key(
                    conn.provider, record_type, record_id, action, max(version, 1)
                ),
                "status": AccountingSyncStatus.PENDING.value,
                "attempts": 0,
                "next_attempt_at": clock.now(),
                "created_by": self._ctx.actor_id,
                "updated_by": self._ctx.actor_id,
            }
        )
        if created:
            log.info(
                "accounting_item_queued",
                provider=conn.provider,
                record_type=record_type,
                record_id=str(record_id),
                action=action,
            )
        return item

    async def _create_of(
        self, conn: AccountingConnection, record_type: str, record_id: uuid.UUID
    ) -> AccountingSyncItem | None:
        creates = await self._r.items.for_record(
            conn.provider, record_type, record_id, action=CREATE, lock=True
        )
        return creates[0] if creates else None

    async def reconcile(self, source_type: str, source_id: uuid.UUID) -> None:
        """Bring one record's items in line with it (the hook's entry point)."""
        if await self.connection() is None:
            return
        match source_type:
            case "party":
                await self.reconcile_contact(source_id)
            case "invoice":
                await self.reconcile_invoice(source_id)
            case "invoice_note":
                await self.reconcile_note(source_id)
            case "payment":
                await self.reconcile_payment(source_id)

    async def reconcile_contact(
        self, party_id: uuid.UUID, *, needed: bool = False
    ) -> AccountingSyncItem | None:
        """A customer goes to the books when its first document needs it (`needed`), and is
        updated when it changes after that. An item not yet done is built from the current
        customer, so it needs no successor."""
        conn = await self.connection()
        if conn is None:
            return None
        row = await self._r.sources.party(party_id)
        if row is None:
            return None
        items = await self._r.items.for_record(conn.provider, CONTACT, party_id, lock=True)
        if not items:
            if not needed:
                return None
            return await self._ensure(conn, CONTACT, party_id, CREATE, row.party.version)
        open_items = [i for i in items if i.status != AccountingSyncStatus.DONE.value]
        if open_items:
            return open_items[-1]
        synced = max(i.record_version for i in items)
        if row.party.version > synced:
            return await self._ensure(conn, CONTACT, party_id, UPDATE, row.party.version)
        return items[-1]

    async def _in_scope(self, conn: AccountingConnection, invoice: Invoice) -> bool:
        """Opening-balance imports are already in the books (the customer typed them in), and so
        are invoices finalised before the connection: neither is ever pushed (ADR 0395 §4)."""
        if await self._r.sources.is_imported(ImportedSubject.INVOICE.value, invoice.id):
            return False
        finalised = invoice.finalized_at or invoice.created_at
        return finalised >= conn.connected_at

    async def reconcile_invoice(self, invoice_id: uuid.UUID) -> AccountingSyncItem | None:
        conn = await self.connection()
        if conn is None:
            return None
        invoice = await self._r.sources.invoice(invoice_id)
        if invoice is None or invoice.kind != InvoiceKind.COMMERCIAL.value:
            return None
        existing = await self._create_of(conn, INVOICE, invoice_id)
        if invoice.status == InvoiceStatus.CANCELLED.value:
            return await self.reconcile_cancellation(INVOICE, invoice_id, version=invoice.version)
        if existing is not None:
            return existing
        if invoice.status not in LIVE_INVOICE or invoice.ref is None:
            return None
        if not await self._in_scope(conn, invoice):
            return None
        await self.reconcile_contact(invoice.customer_id, needed=True)
        return await self._ensure(conn, INVOICE, invoice_id, CREATE, invoice.version)

    async def _invoice_in_books(self, conn: AccountingConnection, invoice_id: uuid.UUID) -> bool:
        """Notes and receipts follow their invoice: only an invoice EximFlow pushes (not an
        import, not one from before the connection) has a document to adjust."""
        create = await self._create_of(conn, INVOICE, invoice_id)
        return create is not None and create.status != AccountingSyncStatus.CANCELLED.value

    async def reconcile_note(self, note_id: uuid.UUID) -> AccountingSyncItem | None:
        conn = await self.connection()
        if conn is None:
            return None
        note = await self._r.sources.note(note_id)
        if note is None:
            return None
        record_type = CREDIT_NOTE if note.kind == "credit" else DEBIT_NOTE
        if note.status == InvoiceNoteStatus.CANCELLED.value:
            return await self.reconcile_cancellation(record_type, note_id, version=note.version)
        existing = await self._create_of(conn, record_type, note_id)
        if existing is not None:
            return existing
        if note.status != InvoiceNoteStatus.ISSUED.value:
            return None
        if not await self._invoice_in_books(conn, note.invoice_id):
            return None
        return await self._ensure(conn, record_type, note_id, CREATE, note.version)

    async def reconcile_payment(self, payment_id: uuid.UUID) -> None:
        """A payment's events reconcile each of its allocations (one receipt each)."""
        for allocation in await self._r.sources.allocations_of_payment(payment_id):
            await self.reconcile_allocation(allocation.id)

    async def reconcile_allocation(self, allocation_id: uuid.UUID) -> AccountingSyncItem | None:
        conn = await self.connection()
        if conn is None:
            return None
        allocation = await self._r.sources.allocation(allocation_id)
        if allocation is None:
            return None
        if allocation.reversed_at is not None:
            return await self.reconcile_cancellation(PAYMENT, allocation_id, version=1)
        existing = await self._create_of(conn, PAYMENT, allocation_id)
        if existing is not None:
            return existing
        if not await self._invoice_in_books(conn, allocation.invoice_id):
            return None
        return await self._ensure(conn, PAYMENT, allocation_id, CREATE, 1)

    async def reconcile_cancellation(
        self, record_type: str, record_id: uuid.UUID, *, version: int
    ) -> AccountingSyncItem | None:
        """The record was cancelled or undone. A create that certainly never reached the books
        is cancelled (kept as the log); one that did, is on its way, or may have (an attempt
        went unanswered) gets one `void` after it."""
        conn = await self.connection()
        if conn is None:
            return None
        voids = await self._r.items.for_record(
            conn.provider, record_type, record_id, action=VOID, lock=True
        )
        if voids:
            return voids[0]
        create = await self._create_of(conn, record_type, record_id)
        if create is None:
            return None
        if not maybe_in_books(create):
            if create.status != AccountingSyncStatus.CANCELLED.value:
                what = b.describe(record_type, await self._record_ref(record_type, record_id))
                self._cancel(create, "cancelled_before_sent", what)
                await self._r.items.flush()
            return None
        return await self._ensure(conn, record_type, record_id, VOID, version)

    def _cancel(self, item: AccountingSyncItem, message: str, what: str) -> None:
        """Never sent: kept as the log with why (Tally's `cancelled_before_sent`)."""
        item.status = AccountingSyncStatus.CANCELLED.value
        item.error_code = SyncErrorCode.CANCELLED_BEFORE_SENT.value
        item.error_message = copy.ACCOUNTING_SYNC_ERRORS[message].format(
            what=what, provider=b.provider_label(item.provider)
        )[:ERROR_MESSAGE_MAX]
        item.updated_by = self._ctx.actor_id
        log.info(
            "accounting_item_cancelled",
            provider=item.provider,
            record_type=item.record_type,
            record_id=str(item.record_id),
            action=item.action,
        )

    # ============================================================ building

    async def _workspace(self) -> tuple[str, str]:
        """(base currency, country)."""
        tenant = await self._r.sources.tenant(self._ctx.tenant_id)
        if tenant is None:
            raise BuildProblemError(
                SyncErrorCode.SOURCE_MISSING, copy.ACCOUNTING_SYNC_ERRORS["source_missing"]
            )
        return tenant.base_currency, tenant.country

    async def _mapped(
        self, provider: str, kind: MappingKind, key: str, *, label: str, currency: str = ""
    ) -> str:
        found = await self._r.mappings.lookup(provider, kind.value, key)
        if found is None:
            raise b.missing_mapping(kind, provider, label=label, currency=currency)
        return found.external_id

    async def _account(self, provider: str, key: AccountKey) -> str:
        label = copy.ACCOUNTING_ACCOUNT_LABELS[key.value]
        return await self._mapped(provider, MappingKind.ACCOUNT, key.value, label=label)

    async def _line_refs(self, provider: str, account: AccountKey, invoice: Invoice) -> LineRefs:
        """The mapped account, the tax rate of the invoice's tax treatment, and the item (where
        the provider needs one): the first one missing is the reason the item waits."""
        account_ref = await self._account(provider, account)
        tax_key = invoice.tax_treatment_code or DEFAULT_KEY
        snapshot = invoice.tax_treatment or {}
        tax_label = (
            str(snapshot.get("name") or invoice.tax_treatment_code)
            if invoice.tax_treatment_code
            else copy.ACCOUNTING_SYNC_ERRORS["tax_default_label"]
        )
        tax_ref = await self._mapped(provider, MappingKind.TAX, tax_key, label=tax_label)
        item_ref: str | None = None
        item_label = copy.ACCOUNTING_ITEM_LABELS[ItemKey.SALES.value]
        if AccountingProviderKey(provider) in ITEM_REQUIRED:
            item_ref = await self._mapped(
                provider, MappingKind.ITEM, ItemKey.SALES.value, label=item_label
            )
        else:
            found = await self._r.mappings.lookup(
                provider, MappingKind.ITEM.value, ItemKey.SALES.value
            )
            item_ref = found.external_id if found else None
        return LineRefs(account=account_ref, tax=tax_ref, item=item_ref)

    def _source_missing(self) -> BuildProblemError:
        return BuildProblemError(
            SyncErrorCode.SOURCE_MISSING, copy.ACCOUNTING_SYNC_ERRORS["source_missing"]
        )

    async def _ref_of(
        self,
        item: AccountingSyncItem,
        record_type: str,
        record_id: uuid.UUID,
        *,
        what: str,
    ) -> ExternalRef:
        """The provider's id of a record this item builds on (its latest done item); waits for
        it when it isn't in the books yet."""
        items = await self._r.items.for_record(item.provider, record_type, record_id)
        done = [
            i for i in items if i.status == AccountingSyncStatus.DONE.value and i.action != VOID
        ]
        created = next((i for i in done if i.action == CREATE and i.external_id), None)
        if created is not None and created.external_id is not None:
            return ExternalRef(b.external_kind(record_type), created.external_id)
        pending = next((i for i in items if i.action == CREATE), None)
        if pending is None and record_type == CONTACT:
            pending = await self.reconcile_contact(record_id, needed=True)
        if pending is None:
            raise self._source_missing()
        raise WaitingForError(pending, what)

    async def _contact_ref(self, item: AccountingSyncItem, invoice: Invoice) -> ExternalRef:
        row = await self._r.sources.party(invoice.customer_id)
        name = row.party.legal_name if row is not None else None
        return await self._ref_of(
            item, CONTACT, invoice.customer_id, what=b.describe(CONTACT, name)
        )

    def _booked(
        self, item: AccountingSyncItem, invoice: Invoice, base: str, what: str
    ) -> Decimal | None:
        try:
            return b.booked_rate(invoice, base)
        except LookupError:
            raise b.rate_missing(
                item.provider,
                what=what,
                currency=invoice.currency,
                base=base,
                on=invoice.issue_date,
            ) from None

    async def build(self, item: AccountingSyncItem) -> AccountingDocument:
        """The provider document for `item`, from the current records and mapping."""
        if item.action == VOID:
            return await self._build_void(item)
        match item.record_type:
            case "contact":
                return await self._build_contact(item)
            case "invoice":
                return await self._build_invoice(item)
            case "credit_note" | "debit_note":
                return await self._build_note(item)
            case "payment":
                return await self._build_payment(item)
        raise self._source_missing()

    async def _build_contact(self, item: AccountingSyncItem) -> AccountingDocument:
        row = await self._r.sources.party(item.record_id)
        if row is None:
            raise self._source_missing()
        existing: ExternalRef | None = None
        if item.action == UPDATE:
            existing = await self._ref_of(
                item, CONTACT, item.record_id, what=b.describe(CONTACT, row.party.legal_name)
            )
        return b.contact(row, key=item.idempotency_key, existing=existing)

    async def _build_invoice(self, item: AccountingSyncItem) -> AccountingDocument:
        invoice = await self._r.sources.invoice(item.record_id)
        if invoice is None or invoice.ref is None:
            raise self._source_missing()
        base, country = await self._workspace()
        row = await self._r.sources.party(invoice.customer_id)
        abroad = row is None or row.party.country != country
        account = AccountKey.EXPORT_SALES if abroad else AccountKey.DOMESTIC_SALES
        refs = await self._line_refs(item.provider, account, invoice)
        rate = self._booked(item, invoice, base, b.describe(INVOICE, invoice.ref))
        contact_ref = await self._contact_ref(item, invoice)
        return b.invoice(
            invoice,
            contact_ref=contact_ref,
            base=base,
            rate=rate,
            refs=refs,
            key=item.idempotency_key,
        )

    async def _build_note(self, item: AccountingSyncItem) -> AccountingDocument:
        note = await self._r.sources.note(item.record_id)
        if note is None:
            raise self._source_missing()
        invoice = await self._r.sources.invoice(note.invoice_id)
        if invoice is None or invoice.ref is None:
            raise self._source_missing()
        base, _ = await self._workspace()
        credit = item.record_type == CREDIT_NOTE
        account = AccountKey.CREDIT_NOTES if credit else AccountKey.DEBIT_NOTES
        refs = await self._line_refs(item.provider, account, invoice)
        rate = self._booked(item, invoice, base, b.describe(item.record_type, note.ref))
        contact_ref = await self._contact_ref(item, invoice)
        invoice_ref = await self._ref_of(
            item, INVOICE, invoice.id, what=b.describe(INVOICE, invoice.ref)
        )
        if credit:
            return b.credit_note(
                note,
                invoice,
                contact_ref=contact_ref,
                invoice_ref=invoice_ref,
                base=base,
                rate=rate,
                refs=refs,
                key=item.idempotency_key,
            )
        return b.debit_note(
            note,
            invoice,
            contact_ref=contact_ref,
            base=base,
            rate=rate,
            refs=refs,
            key=item.idempotency_key,
        )

    async def _recorded_rate(self, currency: str, base: str, on: date) -> Decimal | None:
        rows = [
            RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
            for r in await self._r.sources.rates(
                [currency, base], on=on, max_age_days=RATE_MAX_AGE_DAYS
            )
        ]
        found = report_rate(rows, currency, base, on, max_age_days=RATE_MAX_AGE_DAYS)
        return None if found is None else found.rate

    async def _build_payment(self, item: AccountingSyncItem) -> AccountingDocument:
        allocation = await self._r.sources.allocation(item.record_id)
        if allocation is None:
            raise self._source_missing()
        paid = await self._r.sources.payment(allocation.payment_id)
        invoice = await self._r.sources.invoice(allocation.invoice_id)
        if paid is None or invoice is None or invoice.ref is None:
            raise self._source_missing()
        base, _ = await self._workspace()
        provider = item.provider
        deposit = None
        if paid.bank_account_id is not None:
            found = await self._r.mappings.lookup(
                provider, MappingKind.BANK_ACCOUNT.value, str(paid.bank_account_id)
            )
            deposit = found.external_id if found else None
        if deposit is None:
            deposit = await self._mapped(
                provider, MappingKind.BANK_ACCOUNT, DEFAULT_KEY, label="", currency=paid.currency
            )
        charges_account: str | None = None
        if allocation.bank_charges > 0:
            charges_account = await self._account(provider, AccountKey.BANK_CHARGES)
        recorded: Decimal | None = None
        if invoice.currency != base and not (
            paid.currency == invoice.currency and paid.converted_currency == base
        ):
            recorded = await self._recorded_rate(invoice.currency, base, paid.value_date)
        try:
            rate = b.payment_rate(paid, invoice.currency, base, recorded)
        except LookupError:
            raise b.rate_missing(
                provider,
                what=b.describe(PAYMENT, paid.bank_reference or invoice.ref),
                currency=invoice.currency,
                base=base,
                on=paid.value_date,
            ) from None
        invoice_ref = await self._ref_of(
            item, INVOICE, invoice.id, what=b.describe(INVOICE, invoice.ref)
        )
        return b.payment(
            allocation,
            paid,
            invoice,
            invoice_ref=invoice_ref,
            base=base,
            rate=rate,
            deposit_account=deposit,
            bank_charges_account=charges_account,
            key=item.idempotency_key,
        )

    async def _void_reason(self, item: AccountingSyncItem) -> str | None:
        match item.record_type:
            case "invoice":
                invoice = await self._r.sources.invoice(item.record_id)
                return invoice.cancel_reason if invoice else None
            case "credit_note" | "debit_note":
                note = await self._r.sources.note(item.record_id)
                return note.cancel_reason if note else None
            case "payment":
                allocation = await self._r.sources.allocation(item.record_id)
                return allocation.reversal_reason if allocation else None
        return None

    async def _record_ref(self, record_type: str, record_id: uuid.UUID) -> str | None:
        """The record's human reference for messages (invoice or note number)."""
        match record_type:
            case "invoice":
                invoice = await self._r.sources.invoice(record_id)
                return invoice.ref if invoice else None
            case "credit_note" | "debit_note":
                note = await self._r.sources.note(record_id)
                return note.ref if note else None
        return None

    async def _build_void(self, item: AccountingSyncItem) -> AccountingDocument:
        creates = await self._r.items.for_record(
            item.provider, item.record_type, item.record_id, action=CREATE
        )
        create = creates[0] if creates else None
        if create is None or not maybe_in_books(create):
            raise NothingToDoError(str(item.id))
        if create.status == AccountingSyncStatus.DONE.value and create.external_id is not None:
            target = ExternalRef(b.external_kind(item.record_type), create.external_id)
            return b.void(target, await self._void_reason(item), key=item.idempotency_key)
        number = await self._record_ref(item.record_type, item.record_id)
        what = b.describe(item.record_type, number)
        if create.status in (AccountingSyncStatus.FAILED.value, AccountingSyncStatus.DONE.value):
            # The provider may hold it, but we never got its id: a person checks the books.
            raise BuildProblemError(
                SyncErrorCode.OUTCOME_UNKNOWN,
                copy.ACCOUNTING_SYNC_ERRORS["outcome_unknown"].format(
                    what=what, provider=b.provider_label(item.provider)
                ),
            )
        # Pending again (retried under the same idempotency key), waiting or in flight: the void
        # follows once the create's answer is in.
        raise WaitingForError(create, what)

    async def prepare(self, item: AccountingSyncItem) -> AccountingDocument | None:
        """`build` for the dispatcher: the document, or None when the item can't go now — it
        waits with a readable reason (mapping, rate, a document a person must check), stays
        pending behind what it needs, or is cancelled (a void of something never sent)."""
        now = clock.now()
        try:
            return await self.build(item)
        except BuildProblemError as problem:
            item.status = AccountingSyncStatus.WAITING.value
            item.error_code = problem.code.value
            item.error_message = problem.message
        except WaitingForError as waiting:
            item.status = AccountingSyncStatus.PENDING.value
            item.next_attempt_at = now + DEPENDENCY_RETRY
            item.error_code = SyncErrorCode.WAITING_FOR.value
            item.error_message = copy.ACCOUNTING_SYNC_ERRORS["waiting_for"].format(
                what=waiting.what, provider=b.provider_label(item.provider)
            )[:500]
        except NothingToDoError:
            number = await self._record_ref(item.record_type, item.record_id)
            self._cancel(item, "nothing_to_void", b.describe(item.record_type, number))
        item.updated_by = self._ctx.actor_id
        await self._r.items.flush()
        return None

    # ============================================================ results

    async def mark_sending(self, item: AccountingSyncItem) -> None:
        """The dispatcher hands the item to the provider (one attempt)."""
        item.status = AccountingSyncStatus.SENDING.value
        item.attempts += 1
        item.updated_by = self._ctx.actor_id
        await self._r.items.flush()

    async def apply_result(
        self, item: AccountingSyncItem, outcome: SendOutcome, *, now: datetime
    ) -> None:
        """Done is final; a refusal fails (sending the same again gets the same answer); a
        provider that refuses our sign-in makes the item wait for a reconnect; an unreachable
        one is retried with backoff, then fails."""
        provider = b.provider_label(item.provider)
        item.updated_by = self._ctx.actor_id
        error = outcome.error
        if error is None:
            item.status = AccountingSyncStatus.DONE.value
            item.done_at = now
            item.error_code = None
            item.error_message = None
            if outcome.ref is not None:
                item.external_id = outcome.ref.external_id[:100]
            await self._r.items.flush()
            return
        if isinstance(error, AccountingAuthError):
            item.status = AccountingSyncStatus.WAITING.value
            item.error_code = SyncErrorCode.NEEDS_RECONNECT.value
            item.error_message = copy.ACCOUNTING_SYNC_ERRORS["needs_reconnect"].format(
                provider=provider
            )
            conn = await self._r.connections.active(lock=True)
            if (
                conn is not None
                and conn.provider == item.provider
                and conn.status == ConnectionStatus.CONNECTED.value
            ):
                conn.status = ConnectionStatus.NEEDS_RECONNECT.value
                conn.version += 1
                conn.updated_by = self._ctx.actor_id
                await self._r.connections.flush()
                await record_connection_change(
                    self._ctx,
                    self._r.audit,
                    self._r.events,
                    conn,
                    previous=ConnectionStatus.CONNECTED.value,
                    summary="needs_reconnect",
                    event="accounting.needs_reconnect",
                )
        elif isinstance(error, AccountingValidationError):
            item.status = AccountingSyncStatus.FAILED.value
            item.error_code = SyncErrorCode.PROVIDER_REJECTED.value
            detail = " ".join(str(error).split())[:300] or "no reason given"
            item.error_message = copy.ACCOUNTING_SYNC_ERRORS["provider_rejected"].format(
                provider=provider, detail=detail
            )[:500]
        elif item.attempts >= MAX_ATTEMPTS:
            item.status = AccountingSyncStatus.FAILED.value
            item.error_code = SyncErrorCode.PROVIDER_UNREACHABLE.value
            item.error_message = copy.ACCOUNTING_SYNC_ERRORS["provider_unreachable"].format(
                provider=provider, attempts=item.attempts
            )
        else:
            item.status = AccountingSyncStatus.PENDING.value
            item.error_code = SyncErrorCode.PROVIDER_UNREACHABLE.value
            item.error_message = None
            item.next_attempt_at = now + backoff_delay(
                max(item.attempts, 1), base_s=BACKOFF_BASE_S, cap_s=BACKOFF_CAP_S, rand=self._rand
            )
        await self._r.items.flush()


# ================================================================ one ledger at a time


class AccountingConnections:
    """Connecting, flagging and disconnecting the workspace's books. At most one provider is
    active, and none while Tally sync is on (ADR 0395 §3): checked here, and by a partial unique
    index when two requests race."""

    def __init__(
        self,
        ctx: TenantContext,
        repos: AccountingRepositories,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._audit = audit
        self._events = events

    async def ensure_can_connect(self, provider: AccountingProviderKey) -> None:
        label = b.provider_label(provider.value)
        active = await self._r.connections.active(lock=True)
        if active is not None and active.provider != provider.value:
            raise ConflictError(
                copy.ACCOUNTING["already_connected"].format(
                    current=b.provider_label(active.provider), provider=label
                ),
                details={"code": ALREADY_CONNECTED, "provider": active.provider},
            )
        if await self._r.sources.tally_enabled():
            raise ConflictError(
                copy.ACCOUNTING["tally_active"].format(provider=label),
                details={"code": ALREADY_CONNECTED, "provider": "tally"},
            )

    async def connect(
        self,
        provider: AccountingProviderKey,
        *,
        credentials_ref: str,
        external_org_id: str | None = None,
        external_org_name: str | None = None,
    ) -> AccountingConnection:
        """Connect `provider` as the workspace's books, or refresh its sign-in. Items that
        waited for a reconnect try again."""
        await self.ensure_can_connect(provider)
        now = clock.now()
        conn = await self._r.connections.by_provider(provider.value, lock=True)
        summary = "connected"
        previous = conn.status if conn is not None else None
        if conn is None:
            conn = await self._r.connections.add(
                AccountingConnection(
                    tenant_id=self._ctx.tenant_id,
                    provider=provider.value,
                    status=ConnectionStatus.CONNECTED.value,
                    external_org_id=external_org_id,
                    external_org_name=external_org_name,
                    credentials_ref=credentials_ref,
                    connected_at=now,
                    version=1,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        else:
            if conn.status == ConnectionStatus.DISCONNECTED.value:
                conn.connected_at = now
            else:
                summary = "reconnected"
            conn.status = ConnectionStatus.CONNECTED.value
            conn.disconnected_at = None
            conn.credentials_ref = credentials_ref
            conn.external_org_id = external_org_id or conn.external_org_id
            conn.external_org_name = external_org_name or conn.external_org_name
            conn.version += 1
            conn.updated_by = self._ctx.actor_id
            await self._r.connections.flush()
        await self._r.items.requeue_waiting(
            provider.value, [SyncErrorCode.NEEDS_RECONNECT.value], now
        )
        await self._record(conn, previous, summary, "accounting.connected")
        return conn

    async def disconnect(self, provider: AccountingProviderKey) -> AccountingConnection | None:
        """Stop syncing to `provider`; its tokens are forgotten. Items stay as the log."""
        conn = await self._r.connections.by_provider(provider.value, lock=True)
        if conn is None or conn.status == ConnectionStatus.DISCONNECTED.value:
            return conn
        previous = conn.status
        conn.status = ConnectionStatus.DISCONNECTED.value
        conn.disconnected_at = clock.now()
        conn.credentials_ref = None
        conn.version += 1
        conn.updated_by = self._ctx.actor_id
        await self._r.connections.flush()
        await self._record(conn, previous, "disconnected", "accounting.disconnected")
        return conn

    async def _record(
        self, conn: AccountingConnection, previous: str | None, summary: str, event: str
    ) -> None:
        await record_connection_change(
            self._ctx,
            self._audit,
            self._events,
            conn,
            previous=previous,
            summary=summary,
            event=event,
        )


async def record_connection_change(
    ctx: TenantContext,
    audit: AuditRepository,
    events: EventRepository,
    conn: AccountingConnection,
    *,
    previous: str | None,
    summary: str,
    event: str,
) -> None:
    """Every change of a connection's status is audited and announced (with its label, for the
    activity feed), whoever made it: a person connecting, or a provider refusing our sign-in."""
    label = b.provider_label(conn.provider)
    await audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=CONNECTION_SUBJECT,
        subject_id=conn.id,
        summary=copy.ACCOUNTING[summary].format(provider=label),
        changes={"status": {"from": previous, "to": conn.status}},
    )
    await events.append(
        ctx,
        type=event,
        subject_type=CONNECTION_SUBJECT,
        subject_id=conn.id,
        payload={
            "label": copy.ACCOUNTING_EVENTS[event],
            "provider": conn.provider,
            "provider_label": label,
            "status": conn.status,
        },
    )
