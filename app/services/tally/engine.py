"""The Tally sync engine (ADR 0116): queue items for records, build what the bridge sends, lease
them, and record what Tally answered.

- `reconcile_*` run in the worker (the `tally.reconcile` timer a domain event scheduled): they
  make the record's sync items match the record (one sales voucher per issued invoice, one
  receipt per live allocation, a cancellation when something already in Tally was cancelled). They
  are idempotent: every item has an idempotency key, and running twice changes nothing.
- `build` runs when a bridge leases work: payloads come from the current records and the current
  mapping, so a retry after a mapping fix sends the fixed voucher. An item that can't be built
  waits with a readable reason (`BuildProblemError`) or for another item (`WaitForError`).
- `apply_result` records one outcome per item and its side effects (the party's ledger link,
  names exported from Tally).

Nothing here calls Tally or the network: the bridge pulls (hard rule 4).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.payment_constants import FxRateSource, InvoiceKind, InvoiceNoteStatus, InvoiceStatus
from app.core.tally_constants import (
    LedgerAction,
    MasterKind,
    RateSource,
    SyncKind,
    SyncSource,
    TallySyncStatus,
)
from app.core.tenancy import TenantContext
from app.models.party import Party
from app.models.payments import Invoice, InvoiceNote, PaymentAllocation, PaymentReceived
from app.models.tally import TallySettings, TallySyncItem
from app.packs.registry import get_pack
from app.repositories.tally import PartyRow, TallyRepositories
from app.schemas.tally import (
    BridgeItem,
    CancelItem,
    ExportBody,
    ExportItem,
    ItemResult,
    LedgerBody,
    LedgerItem,
    MastersExport,
    VoucherBody,
    VoucherItem,
)
from app.services.payments.ageing import RateRow, ReportRate, report_rate
from app.services.tally import purchase, readback
from app.services.tally import vouchers as v
from app.services.tally.outcomes import transition, what
from app.services.tally.vouchers import BuildProblemError

ZERO = Decimal(0)
PARTY = SyncSource.PARTY.value
INVOICE = SyncSource.INVOICE.value
NOTE = SyncSource.INVOICE_NOTE.value
ALLOCATION = SyncSource.PAYMENT_ALLOCATION.value
# The timer subject for a payment's allocations (a payment is reconciled as a whole).
PAYMENT_SUBJECT = "payment"
LIVE_INVOICE = frozenset(
    {
        InvoiceStatus.OPEN.value,
        InvoiceStatus.PARTIALLY_PAID.value,
        InvoiceStatus.PAID.value,
        InvoiceStatus.CREDITED.value,
    }
)
# Items not yet with a bridge: a cancelled record just drops them.
UNSENT = frozenset(
    {
        TallySyncStatus.PENDING.value,
        TallySyncStatus.FAILED.value,
        TallySyncStatus.NEEDS_ATTENTION.value,
    }
)


class WaitForError(Exception):
    """The item can't go before another one (the party's ledger, the invoice's sales voucher)."""

    def __init__(self, item: TallySyncItem) -> None:
        super().__init__(str(item.id))
        self.item = item


class ResolvedError(Exception):
    """The item is settled without the bridge: matched to an existing ledger, or nothing left to
    do because the record was cancelled before it reached Tally."""

    def __init__(self, status: TallySyncStatus, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def sales_key(invoice_id: uuid.UUID) -> str:
    return f"{SyncKind.SALES_VOUCHER.value}:{invoice_id}"


def note_key(kind: SyncKind, note_id: uuid.UUID) -> str:
    return f"{kind.value}:{note_id}"


def receipt_key(allocation_id: uuid.UUID) -> str:
    return f"{SyncKind.RECEIPT_VOUCHER.value}:{allocation_id}"


def cancel_key(original_id: uuid.UUID) -> str:
    return f"{SyncKind.CANCEL_VOUCHER.value}:{original_id}"


def ledger_key(party_id: uuid.UUID, version: int) -> str:
    return f"{SyncKind.LEDGER.value}:{party_id}:v{version}"


def _sent_item(item: TallySyncItem) -> dict[str, Any] | None:
    payload = item.payload or {}
    sent = payload.get("item")
    return sent if isinstance(sent, dict) else None


def basis_of(item: TallySyncItem) -> dict[str, Any]:
    """The booking and party ledger a built voucher item stored (#654 reads it for payments)."""
    return _basis(item)


def _basis(item: TallySyncItem) -> dict[str, Any]:
    payload = item.payload or {}
    basis = payload.get("basis")
    return basis if isinstance(basis, dict) else {}


@dataclass
class Mapping:
    """The settings row in the shape the builders take."""

    settings: TallySettings
    base: str
    country: str
    tax_label: str

    @property
    def ledgers(self) -> v.Ledgers:
        s = self.settings
        return v.Ledgers(
            sales=s.sales_ledger,
            credit_note=s.credit_note_ledger,
            debit_note=s.debit_note_ledger,
            bank=s.bank_ledger,
            bank_by_account=dict(s.bank_ledgers or {}),
            bank_charges=s.bank_charges_ledger,
            forex=s.forex_gain_loss_ledger,
            round_off=s.round_off_ledger,
            tax=s.tax_ledger,
            tax_label=self.tax_label,
            # --- #654 purchase vouchers
            purchase=s.purchase_ledger,
            expense=s.expense_ledger,
            input_tax=s.input_tax_ledger,
            input_igst=s.input_igst_ledger,
            input_cgst=s.input_cgst_ledger,
            input_sgst=s.input_sgst_ledger,
            # --- end #654
        )

    @property
    def types(self) -> v.VoucherTypes:
        s = self.settings
        return v.VoucherTypes(
            sales=s.sales_voucher_type,
            receipt=s.receipt_voucher_type,
            credit_note=s.credit_note_voucher_type,
            debit_note=s.debit_note_voucher_type,
            # --- #654 purchase vouchers
            purchase=s.purchase_voucher_type,
            payment=s.payment_voucher_type,
            # --- end #654
        )


class TallySyncEngine:
    def __init__(self, ctx: TenantContext, repos: TallyRepositories) -> None:
        self._ctx = ctx
        self._r = repos
        # --- #675 tally read-back: what a names export changed, for the caller's audit rows.
        self.readback_changes: list[readback.Change] = []
        # --- end #675

    # ============================================================ settings

    async def mapping(self) -> Mapping | None:
        """The workspace's mapping when sync is on (None otherwise)."""
        settings = await self._r.settings.current()
        if settings is None or not settings.enabled or not settings.company_name:
            return None
        return await self.mapping_for(settings)

    async def workspace(self) -> tuple[str, str, str]:
        """(base currency, country, the pack's name for a note's tax part)."""
        tenant = await self._r.sources.tenant(self._ctx.tenant_id)
        country = tenant.country if tenant else "ZZ"
        pack = get_pack(country)
        label = pack.accounting.tax_label if pack.accounting else "Tax"
        return (tenant.base_currency if tenant else "XXX"), country, label

    async def mapping_for(self, settings: TallySettings) -> Mapping:
        base, country, label = await self.workspace()
        return Mapping(settings=settings, base=base, country=country, tax_label=label)

    # ============================================================ queueing

    async def _ensure(
        self,
        *,
        kind: SyncKind,
        source_type: str,
        source_id: uuid.UUID,
        key: str,
        ref: str | None,
        party_id: uuid.UUID | None = None,
        revision: int = 1,
        depends_on: uuid.UUID | None = None,
    ) -> tuple[TallySyncItem, bool]:
        return await self._r.items.ensure(
            {
                "tenant_id": self._ctx.tenant_id,
                "kind": kind.value,
                "source_type": source_type,
                "source_id": source_id,
                "source_ref": (ref or "")[:200] or None,
                "party_id": party_id,
                "revision": revision,
                "idempotency_key": key,
                "status": TallySyncStatus.PENDING.value,
                "attempts": 0,
                "generation": 0,
                "next_attempt_at": clock.now(),
                "depends_on_id": depends_on,
                "created_by": self._ctx.actor_id,
                "updated_by": self._ctx.actor_id,
            }
        )

    async def ensure_export(self) -> tuple[TallySyncItem, bool]:
        """One masters export at a time: a pending or leased one is reused."""
        existing = await self._r.items.open_export()
        if existing is not None:
            return existing, False
        return await self._ensure(
            kind=SyncKind.EXPORT_MASTERS,
            source_type=SyncSource.WORKSPACE.value,
            source_id=self._ctx.tenant_id,
            key=f"{SyncKind.EXPORT_MASTERS.value}:{uuid.uuid4()}",
            ref=None,
        )

    async def _drop_or_cancel(self, original: TallySyncItem, *, reason_ref: str | None) -> None:
        """The record behind `original` was cancelled or undone: if its voucher reached (or may
        be reaching) Tally, cancel it there after it; if not, it is never sent."""
        if original.status in UNSENT:
            original.status = TallySyncStatus.CANCELLED.value
            original.error_code = "cancelled_before_sent"
            original.error_message = copy.TALLY_SYNC_ERRORS["cancelled_before_sent"]
            original.updated_by = self._ctx.actor_id
            await self._r.items.flush()
            return
        if original.status in (TallySyncStatus.SUCCEEDED.value, TallySyncStatus.LEASED.value):
            await self._ensure(
                kind=SyncKind.CANCEL_VOUCHER,
                source_type=original.source_type,
                source_id=original.source_id,
                key=cancel_key(original.id),
                ref=reason_ref or original.source_ref,
                party_id=original.party_id,
                depends_on=original.id,
            )

    async def reconcile(self, source_type: str, source_id: uuid.UUID) -> None:
        mapping = await self.mapping()
        if mapping is None:
            return
        sync_from = mapping.settings.sync_from
        match source_type:
            case "party":
                await self.reconcile_party(source_id)
            case "invoice":
                await self.reconcile_invoice(source_id, sync_from)
            case "invoice_note":
                await self.reconcile_note(source_id, sync_from)
            case "payment":
                await self.reconcile_payment(source_id, sync_from)
            # --- #654 purchase vouchers
            case SyncSource.VENDOR_BILL.value:
                await purchase.reconcile_vendor_bill(self, source_id, sync_from)
            case SyncSource.OUTGOING_PAYMENT.value:
                await purchase.reconcile_outgoing_payment(self, source_id, sync_from)
            # --- end #654

    async def reconcile_party(
        self, party_id: uuid.UUID, *, needed: bool = False
    ) -> TallySyncItem | None:
        """A customer's ledger: created once, altered when the customer changes — only ledgers
        EximFlow created; a ledger a person linked is theirs and never altered. `needed`: a
        voucher needs this party's ledger, whatever its roles or archive state."""
        row = await self._r.sources.party(party_id)
        if row is None:
            return None
        party = row.party
        link = await self._r.party_ledgers.for_party(party_id)
        # --- #654 purchase vouchers: a supplier is skipped unless a voucher needs its ledger or
        # EximFlow already created it (so a renamed supplier's ledger is altered like a customer's).
        sync_created = link is not None and link.created_by_sync
        if not needed and (
            party.archived_at is not None or ("customer" not in party.roles and not sync_created)
        ):
            return None
        # --- end #654
        if link is not None and (not link.created_by_sync or link.synced_version >= party.version):
            return None
        await self._r.items.supersede_ledgers(party_id, below=party.version)
        item, _ = await self._ensure(
            kind=SyncKind.LEDGER,
            source_type=PARTY,
            source_id=party_id,
            key=ledger_key(party_id, party.version),
            ref=party.legal_name,
            party_id=party_id,
            revision=party.version,
        )
        return item

    async def reconcile_invoice(
        self, invoice_id: uuid.UUID, sync_from: date | None
    ) -> TallySyncItem | None:
        invoice = await self._r.sources.invoice(invoice_id)
        if invoice is None or invoice.kind != InvoiceKind.COMMERCIAL.value:
            return None
        existing = await self._r.items.by_key(sales_key(invoice_id), lock=True)
        if await self._imported(INVOICE, invoice_id):  # --- #24 skip imported
            return await self._skip_imported(existing)
        if invoice.status == InvoiceStatus.CANCELLED.value:
            if existing is not None:
                await self._drop_or_cancel(existing, reason_ref=invoice.ref)
            return existing
        if invoice.status not in LIVE_INVOICE or invoice.ref is None:
            return existing
        if existing is None and sync_from is not None and invoice.issue_date < sync_from:
            return None
        item, _ = await self._ensure(
            kind=SyncKind.SALES_VOUCHER,
            source_type=INVOICE,
            source_id=invoice_id,
            key=sales_key(invoice_id),
            ref=invoice.ref,
            party_id=invoice.customer_id,
        )
        return item

    async def reconcile_note(self, note_id: uuid.UUID, sync_from: date | None) -> None:
        note = await self._r.sources.note(note_id)
        if note is None:
            return
        kind = (
            SyncKind.CREDIT_NOTE_VOUCHER if note.kind == "credit" else SyncKind.DEBIT_NOTE_VOUCHER
        )
        existing = await self._r.items.by_key(note_key(kind, note_id), lock=True)
        if note.status == InvoiceNoteStatus.CANCELLED.value:
            if existing is not None:
                await self._drop_or_cancel(existing, reason_ref=note.ref)
            return
        # TODO(ADR 0117): an issued note whose amount changes after its voucher reached Tally is
        # not re-posted (Tally voucher alteration is not verified); unsent items rebuild anyway.
        if existing is None and sync_from is not None and note.note_date < sync_from:
            return
        invoice = await self._r.sources.invoice(note.invoice_id)
        await self._ensure(
            kind=kind,
            source_type=NOTE,
            source_id=note_id,
            key=note_key(kind, note_id),
            ref=note.ref,
            party_id=invoice.customer_id if invoice else None,
        )

    async def reconcile_payment(self, payment_id: uuid.UUID, sync_from: date | None) -> None:
        payment = await self._r.sources.payment(payment_id)
        if payment is None:
            return
        for allocation in await self._r.sources.allocations_of_payment(payment_id):
            existing = await self._r.items.by_key(receipt_key(allocation.id), lock=True)
            invoice = await self._r.sources.invoice(allocation.invoice_id)
            ref = f"{invoice.ref if invoice else ''} receipt".strip()
            if allocation.reversed_at is not None:
                if existing is not None:
                    await self._drop_or_cancel(existing, reason_ref=ref)
                continue
            if existing is None and sync_from is not None and payment.value_date < sync_from:
                continue
            await self._ensure(
                kind=SyncKind.RECEIPT_VOUCHER,
                source_type=ALLOCATION,
                source_id=allocation.id,
                key=receipt_key(allocation.id),
                ref=ref,
                party_id=invoice.customer_id if invoice else None,
            )

    # ============================================================ building

    async def build(
        self, item: TallySyncItem, batch: dict[uuid.UUID, TallySyncItem], mapping: Mapping | None
    ) -> BridgeItem:
        """The bridge item for `item` (stored on it as what was sent). Only a names export can
        be built without a mapping (sync off)."""
        kind = SyncKind(item.kind)
        if mapping is None and kind is not SyncKind.EXPORT_MASTERS:
            raise BuildProblemError(
                "mapping_missing", field=copy.TALLY_MAPPING_LABELS["company_name"]
            )
        # --- #24 skip imported: an item queued before the import check never builds a voucher.
        # Only invoices are ever imported (IMPORTED_SUBJECTS), so for note and receipt kinds this
        # finds nothing; what stops those is the imported-invoice check in `_bill`.
        if kind in VOUCHER_KINDS and await self._imported(item.source_type, item.source_id):
            raise self._imported_resolution(item, kind)
        built: BridgeItem
        basis: dict[str, Any] = {}
        match kind:
            case SyncKind.EXPORT_MASTERS:
                built = ExportItem(
                    id=item.id,
                    generation=item.generation,
                    export=ExportBody(kinds=list(MasterKind)),
                )
            case SyncKind.LEDGER:
                assert mapping is not None
                built = await self._build_ledger(item, mapping)
            case SyncKind.SALES_VOUCHER:
                assert mapping is not None
                built, basis = await self._build_sales(item, batch, mapping)
            case SyncKind.CREDIT_NOTE_VOUCHER | SyncKind.DEBIT_NOTE_VOUCHER:
                assert mapping is not None
                built, basis = await self._build_note(item, batch, mapping)
            case SyncKind.RECEIPT_VOUCHER:
                assert mapping is not None
                built, basis = await self._build_receipt(item, batch, mapping)
            case SyncKind.CANCEL_VOUCHER:
                built = await self._build_cancel(item)
            # --- #654 purchase vouchers
            case SyncKind.PURCHASE_VOUCHER:
                assert mapping is not None
                built, basis = await purchase.build_purchase(self, item, batch, mapping)
            case SyncKind.PAYMENT_VOUCHER:
                assert mapping is not None
                built, basis = await purchase.build_payment(self, item, batch, mapping)
            # --- end #654
        item.payload = {"item": built.model_dump(mode="json"), "basis": basis}
        return built

    # ---------------------------------------------------------------- party ledgers

    def _party_facts(self, row: PartyRow, mapping: Mapping) -> v.PartyFacts:
        party: Party = row.party
        address = row.address
        lines: list[str] = []
        if address is not None:
            lines = [address.line1, address.line2 or "", address.city]
        return v.PartyFacts(
            id=party.id,
            legal_name=party.legal_name,
            display_name=party.display_name,
            country=party.country,
            country_name=row.country_name,
            default_currency=party.default_currency,
            address=lines,
            region=address.region if address else None,
            postal_code=address.postal_code if address else None,
            email=row.email,
            domestic=party.country == mapping.country,
        )

    async def _build_ledger(self, item: TallySyncItem, mapping: Mapping) -> LedgerItem:
        row = await self._r.sources.party(item.source_id)
        if row is None:
            raise BuildProblemError("source_missing")
        party = row.party
        settings = mapping.settings
        link = await self._r.party_ledgers.for_party(party.id)
        if link is not None and not link.created_by_sync:
            raise ResolvedError(
                TallySyncStatus.SUCCEEDED,
                "matched_existing_ledger",
                copy.TALLY_SYNC_ERRORS["matched_existing_ledger"].format(name=link.ledger_name),
            )
        action = LedgerAction.ALTER
        if link is not None:
            name = link.ledger_name
        else:
            override = (settings.party_ledgers or {}).get(str(party.id))
            name = override or v.ledger_name(
                self._party_facts(row, mapping), settings.party_ledger_template
            )
            if override or await self._r.masters.exists(MasterKind.LEDGER.value, name):
                await self._r.party_ledgers.upsert(
                    tenant_id=self._ctx.tenant_id,
                    party_id=party.id,
                    ledger_name=name,
                    created_by_sync=False,
                    synced_version=party.version,
                )
                raise ResolvedError(
                    TallySyncStatus.SUCCEEDED,
                    "matched_existing_ledger",
                    copy.TALLY_SYNC_ERRORS["matched_existing_ledger"].format(name=name),
                )
            action = LedgerAction.CREATE
        body = v.ledger_body(
            self._party_facts(row, mapping),
            name=name,
            action=action,
            # --- #654 purchase vouchers: a supplier (not also a customer) sits under its own group
            group=(
                settings.supplier_group
                if "supplier" in party.roles and "customer" not in party.roles
                else settings.customer_group
            ),
            # --- end #654
        )
        if action is LedgerAction.ALTER and await self._ledger_unchanged(party.id, body):
            raise ResolvedError(
                TallySyncStatus.SUCCEEDED,
                "ledger_unchanged",
                copy.TALLY_SYNC_ERRORS["ledger_unchanged"],
            )
        return LedgerItem(id=item.id, generation=item.generation, ledger=body)

    async def _ledger_unchanged(self, party_id: uuid.UUID, body: LedgerBody) -> bool:
        """A change to the customer that Tally's ledger doesn't show (terms, notes...) sends
        nothing: the last ledger Tally accepted already says the same."""
        for previous in reversed(await self._r.items.for_source(PARTY, party_id)):
            if previous.status != TallySyncStatus.SUCCEEDED.value:
                continue
            sent = (_sent_item(previous) or {}).get("ledger")
            if not isinstance(sent, dict):
                continue
            new = body.model_dump(mode="json")
            return {k: v for k, v in sent.items() if k != "action"} == {
                k: v for k, v in new.items() if k != "action"
            }
        return False

    async def party_ledger(self, party_id: uuid.UUID, batch: dict[uuid.UUID, TallySyncItem]) -> str:
        """The ledger a party's vouchers post to; waits for its ledger item when there is none."""
        link = await self._r.party_ledgers.for_party(party_id)
        if link is not None:
            return link.ledger_name
        settings = await self._r.settings.current()
        override = (settings.party_ledgers or {}).get(str(party_id)) if settings else None
        if override:
            return override
        ledger = await self._r.items.latest_ledger(party_id)
        if ledger is None:
            ledger = await self.reconcile_party(party_id, needed=True)
            if ledger is None:
                raise BuildProblemError("source_missing")
        if ledger.id in batch or ledger.status == TallySyncStatus.SUCCEEDED.value:
            sent = _sent_item(ledger) or {}
            body = sent.get("ledger")
            if isinstance(body, dict) and isinstance(body.get("name"), str):
                return str(body["name"])
        self._wait_or_fail(ledger)
        raise WaitForError(ledger)

    def _wait_or_fail(self, dependency: TallySyncItem) -> None:
        if dependency.status in (
            TallySyncStatus.FAILED.value,
            TallySyncStatus.NEEDS_ATTENTION.value,
            TallySyncStatus.CANCELLED.value,
            TallySyncStatus.SUPERSEDED.value,
        ):
            raise BuildProblemError(
                "dependency_failed",
                what=what(SyncKind(dependency.kind), dependency.source_ref),
            )

    # ---------------------------------------------------------------- vouchers

    async def _booking(self, invoice: Invoice, mapping: Mapping) -> v.Booking:
        """The rate a foreign invoice is booked at: the most recent recorded rate on or before
        its date within the configured age (source preference as the ageing report)."""
        return await self._booking_for(
            invoice.currency, invoice.issue_date, invoice.ref or "", mapping
        )

    async def _booking_for(self, currency: str, on: date, ref: str, mapping: Mapping) -> v.Booking:
        """`_booking` for any record: its currency, date and reference (#654)."""
        base = mapping.base
        if currency == base:
            return v.Booking(base, base)
        settings = mapping.settings
        rate = await self._rate(currency, base, on, settings.rate_max_age_days, settings)
        if rate is None:
            raise BuildProblemError(
                "rate_missing",
                currency=currency,
                base=base,
                date=on.isoformat(),
                days=str(settings.rate_max_age_days),
                ref=ref,
            )
        return v.Booking(
            currency,
            base,
            rate.rate,
            rate.rate_date,
            rate.source.value,
            rate.fx_rate_id,
        )

    async def _rate(
        self, currency: str, base: str, on: date, max_age: int, settings: TallySettings
    ) -> ReportRate | None:
        rows = [
            RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
            for r in await self._r.sources.rates([currency, base], on=on, max_age_days=max_age)
        ]
        source = (
            None
            if settings.rate_source == RateSource.ANY.value
            else FxRateSource(settings.rate_source)
        )
        return report_rate(rows, currency, base, on, max_age_days=max_age, source=source)

    @staticmethod
    def _invoice_facts(invoice: Invoice) -> v.InvoiceFacts:
        assert invoice.ref is not None
        return v.InvoiceFacts(
            id=invoice.id,
            ref=invoice.ref,
            currency=invoice.currency,
            issue_date=invoice.issue_date,
            total=invoice.total_amount,
            buyer_reference=invoice.buyer_reference,
        )

    def _set_voucher(self, item: TallySyncItem, body: VoucherBody) -> VoucherItem:
        item.voucher_type = body.type
        item.voucher_number = body.number
        item.voucher_date = body.date
        return VoucherItem(id=item.id, generation=item.generation, voucher=body)

    async def _build_sales(
        self, item: TallySyncItem, batch: dict[uuid.UUID, TallySyncItem], mapping: Mapping
    ) -> tuple[VoucherItem, dict[str, Any]]:
        invoice = await self._r.sources.invoice(item.source_id)
        if invoice is None or invoice.ref is None:
            raise BuildProblemError("source_missing")
        if invoice.status == InvoiceStatus.CANCELLED.value:
            raise ResolvedError(
                TallySyncStatus.CANCELLED,
                "cancelled_before_sent",
                copy.TALLY_SYNC_ERRORS["cancelled_before_sent"],
            )
        party = await self.party_ledger(invoice.customer_id, batch)
        booking = await self._booking(invoice, mapping)
        body = v.sales_voucher(
            self._invoice_facts(invoice),
            party_ledger=party,
            booking=booking,
            ledgers=mapping.ledgers,
            types=mapping.types,
        )
        return self._set_voucher(item, body), {"booking": booking.as_basis(), "party": party}

    async def _bill(
        self, invoice: Invoice, batch: dict[uuid.UUID, TallySyncItem], mapping: Mapping
    ) -> tuple[v.Booking, str]:
        """The invoice's booking rate and party ledger, from its sales voucher: notes and
        receipts adjust the bill that voucher created."""
        # --- #24 skip imported: an opening-balance invoice's bill is Tally's own opening bill,
        # which EximFlow never posts against; the person posts this entry by hand.
        if await self._imported(INVOICE, invoice.id):
            raise BuildProblemError(INVOICE_IMPORTED, ref=invoice.ref or "")
        sales = await self._r.items.by_key(sales_key(invoice.id))
        if sales is None:
            sync_from = mapping.settings.sync_from
            if sync_from is not None and invoice.issue_date < sync_from:
                raise BuildProblemError(
                    "invoice_not_synced", ref=invoice.ref or "", date=sync_from.isoformat()
                )
            sales = await self.reconcile_invoice(invoice.id, sync_from)
            if sales is None:
                raise BuildProblemError("source_missing")
            raise WaitForError(sales)
        if sales.status != TallySyncStatus.SUCCEEDED.value and sales.id not in batch:
            self._wait_or_fail(sales)
            raise WaitForError(sales)
        basis = _basis(sales)
        booking_data = basis.get("booking")
        party = basis.get("party")
        if not isinstance(booking_data, dict) or not isinstance(party, str):
            raise BuildProblemError("source_missing")
        return v.Booking.from_basis(booking_data), party

    @staticmethod
    def _cleared_before(
        notes: list[InvoiceNote],
        allocations: list[PaymentAllocation],
        *,
        until: tuple[datetime, uuid.UUID],
    ) -> Decimal:
        """What credit notes and receipts cleared from the bill before `until` (creation
        order), in the invoice's currency."""
        total = ZERO
        for n in notes:
            if n.kind == "credit" and (n.created_at, n.id) < until:
                total += n.amount
        for a in allocations:
            if a.reversed_at is None and (a.created_at, a.id) < until:
                total += a.invoice_amount + a.bank_charges
        return total

    async def _build_note(
        self, item: TallySyncItem, batch: dict[uuid.UUID, TallySyncItem], mapping: Mapping
    ) -> tuple[VoucherItem, dict[str, Any]]:
        note = await self._r.sources.note(item.source_id)
        if note is None:
            raise BuildProblemError("source_missing")
        if note.status == InvoiceNoteStatus.CANCELLED.value:
            raise ResolvedError(
                TallySyncStatus.CANCELLED,
                "cancelled_before_sent",
                copy.TALLY_SYNC_ERRORS["cancelled_before_sent"],
            )
        invoice = await self._r.sources.invoice(note.invoice_id)
        if invoice is None or invoice.ref is None:
            raise BuildProblemError("source_missing")
        booking, party = await self._bill(invoice, batch, mapping)
        notes = await self._r.sources.issued_notes(invoice.id)
        until = (note.created_at, note.id)
        if note.kind == "credit":
            allocations = await self._r.sources.allocations_of_invoice(invoice.id)
            before = self._cleared_before(notes, allocations, until=until)
        else:
            before = invoice.total_amount + sum(
                (n.amount for n in notes if n.kind == "debit" and (n.created_at, n.id) < until),
                ZERO,
            )
        body = v.note_voucher(
            v.NoteFacts(
                id=note.id,
                ref=note.ref,
                kind=note.kind,
                note_date=note.note_date,
                amount=note.amount,
                tax_amount=note.tax_amount,
                reason=note.reason,
            ),
            self._invoice_facts(invoice),
            party_ledger=party,
            booking=booking,
            before=before,
            ledgers=mapping.ledgers,
            types=mapping.types,
        )
        return self._set_voucher(item, body), {"booking": booking.as_basis(), "party": party}

    async def _build_receipt(
        self, item: TallySyncItem, batch: dict[uuid.UUID, TallySyncItem], mapping: Mapping
    ) -> tuple[VoucherItem, dict[str, Any]]:
        allocation = await self._r.sources.allocation(item.source_id)
        if allocation is None:
            raise BuildProblemError("source_missing")
        if allocation.reversed_at is not None:
            raise ResolvedError(
                TallySyncStatus.CANCELLED,
                "cancelled_before_sent",
                copy.TALLY_SYNC_ERRORS["cancelled_before_sent"],
            )
        payment = await self._r.sources.payment(allocation.payment_id)
        invoice = await self._r.sources.invoice(allocation.invoice_id)
        if payment is None or invoice is None or invoice.ref is None:
            raise BuildProblemError("source_missing")
        booking, party = await self._bill(invoice, batch, mapping)
        base = mapping.base
        invoice_allocations = await self._r.sources.allocations_of_invoice(invoice.id)
        notes = await self._r.sources.issued_notes(invoice.id)
        until = (allocation.created_at, allocation.id)
        cleared_before = self._cleared_before(notes, invoice_allocations, until=until)
        sequence = 1 + sum(1 for a in invoice_allocations if (a.created_at, a.id) < until)
        payment_allocations = await self._r.sources.allocations_of_payment(payment.id)
        allocated_before = sum(
            (
                a.amount
                for a in payment_allocations
                if a.reversed_at is None and (a.created_at, a.id) < until
            ),
            ZERO,
        )
        payment_rate = await self._payment_rate(payment, mapping)
        facts = self._payment_facts(payment)
        allocation_facts = v.AllocationFacts(
            id=allocation.id,
            amount=allocation.amount,
            invoice_amount=allocation.invoice_amount,
            bank_charges=allocation.bank_charges,
        )
        bank = v.bank_side(
            facts,
            allocation_facts,
            allocated_before=allocated_before,
            base=base,
            payment_rate=payment_rate,
            label=f"{invoice.ref} receipt",
            rate_age_days=mapping.settings.rate_max_age_days,
        )
        body = v.receipt_voucher(
            allocation_facts,
            facts,
            self._invoice_facts(invoice),
            number=v.receipt_number(invoice.ref, sequence, allocation.id),
            party_ledger=party,
            booking=booking,
            cleared_before=cleared_before,
            bank=bank,
            ledgers=mapping.ledgers,
            types=mapping.types,
        )
        return self._set_voucher(item, body), {"booking": booking.as_basis(), "party": party}

    async def _payment_rate(self, payment: PaymentReceived, mapping: Mapping) -> Decimal | None:
        base = mapping.base
        if payment.currency == base or payment.converted_currency == base:
            return None
        settings = mapping.settings
        rate = await self._rate(
            payment.currency, base, payment.value_date, settings.rate_max_age_days, settings
        )
        return None if rate is None else rate.rate

    @staticmethod
    def _payment_facts(payment: PaymentReceived) -> v.PaymentFacts:
        return v.PaymentFacts(
            id=payment.id,
            currency=payment.currency,
            amount=payment.amount,
            value_date=payment.value_date,
            bank_reference=payment.bank_reference,
            bank_account_id=payment.bank_account_id,
            converted_amount=payment.converted_amount,
            converted_currency=payment.converted_currency,
        )

    async def _build_cancel(self, item: TallySyncItem) -> CancelItem:
        original = await self._r.items.get_one(item.depends_on_id) if item.depends_on_id else None
        if original is None or original.status in (
            TallySyncStatus.PENDING.value,
            TallySyncStatus.FAILED.value,
            TallySyncStatus.NEEDS_ATTENTION.value,
            TallySyncStatus.CANCELLED.value,
            TallySyncStatus.SUPERSEDED.value,
        ):
            if original is not None and original.status in UNSENT:
                original.status = TallySyncStatus.CANCELLED.value
                original.error_code = "cancelled_before_sent"
                original.error_message = copy.TALLY_SYNC_ERRORS["cancelled_before_sent"]
            raise ResolvedError(
                TallySyncStatus.CANCELLED,
                "nothing_to_cancel",
                copy.TALLY_SYNC_ERRORS["nothing_to_cancel"],
            )
        if original.status == TallySyncStatus.LEASED.value:
            raise WaitForError(original)
        assert original.voucher_type is not None
        assert original.voucher_number is not None
        assert original.voucher_date is not None
        body = v.cancel_body(
            voucher_type=original.voucher_type,
            number=original.voucher_number,
            voucher_date=original.voucher_date,
            reason=await self._cancel_reason(original),
        )
        item.voucher_type = original.voucher_type
        item.voucher_number = original.voucher_number
        item.voucher_date = original.voucher_date
        return CancelItem(id=item.id, generation=item.generation, cancel=body)

    async def _cancel_reason(self, original: TallySyncItem) -> str | None:
        match original.source_type:
            case "invoice":
                invoice = await self._r.sources.invoice(original.source_id)
                return invoice.cancel_reason if invoice else None
            case "invoice_note":
                note = await self._r.sources.note(original.source_id)
                return note.cancel_reason if note else None
            case "payment_allocation":
                allocation = await self._r.sources.allocation(original.source_id)
                return allocation.reversal_reason if allocation else None
            # --- #654 purchase vouchers
            case SyncSource.VENDOR_BILL.value:
                bill = await self._r.purchase.bill(original.source_id)
                return bill.status_reason if bill else None
            case SyncSource.OUTGOING_PAYMENT.value:
                paid = await self._r.purchase.payment(original.source_id)
                return paid.cancel_reason if paid else None
            # --- end #654
        return None

    # ============================================================ results

    async def apply_result(self, item: TallySyncItem, result: ItemResult, *, now: datetime) -> None:
        kind = SyncKind(item.kind)
        counters = result.counters.model_dump() if result.counters else None
        step = transition(
            result.outcome,
            kind=kind,
            ref=item.source_ref,
            attempts=item.attempts,
            now=now,
            line_errors=list(result.line_errors),
            message=result.message,
            counters=counters,
        )
        item.status = step.status.value
        item.error_code = step.error_code
        item.error_message = step.error_message
        item.error_detail = step.detail or None
        item.updated_by = self._ctx.actor_id
        if step.next_attempt_at is not None:
            item.next_attempt_at = step.next_attempt_at
        if step.status is not TallySyncStatus.SUCCEEDED:
            await self._r.items.flush()
            return
        item.succeeded_at = now
        item.tally_id = result.tally_id
        if kind is SyncKind.LEDGER:
            sent = _sent_item(item) or {}
            body = sent.get("ledger")
            if isinstance(body, dict) and isinstance(body.get("name"), str):
                await self._r.party_ledgers.upsert(
                    tenant_id=self._ctx.tenant_id,
                    party_id=item.source_id,
                    ledger_name=str(body["name"]),
                    created_by_sync=True,
                    synced_version=item.revision,
                )
        elif kind is SyncKind.EXPORT_MASTERS and result.masters is not None:
            await self._store_masters(result.masters, now)
        await self._r.items.flush()

    async def _store_masters(self, masters: MastersExport, now: datetime) -> None:
        # --- #675 tally read-back (ADR 0733): the settings row first (the match rules read its
        # groups), names with GUIDs per kind that Tally sent, then links follow what changed.
        settings = await self._r.settings.current(lock=True)
        if settings is None:
            # Names arrive before anyone saved a mapping: a default (sync off) row holds the time;
            # version 0, so the first save still sends `If-Match: W/"0"`.
            settings = await self._r.settings.add(
                TallySettings(tenant_id=self._ctx.tenant_id, version=0, masters_synced_at=now)
            )
        for kind in MasterKind:
            # An empty list means the bridge didn't export that kind: keep what we have.
            rows = readback.clean_export(getattr(masters, kind.value))
            if not rows:
                continue
            await self._r.master_store.replace(
                tenant_id=self._ctx.tenant_id,
                kind=kind.value,
                rows=[(r.name, r.parent, r.guid) for r in rows],
                now=now,
            )
        result = await readback.apply_masters(self._r, self._ctx.tenant_id, masters, settings, now)
        self.readback_changes.extend(result.changes)
        settings.masters_synced_at = now
        # --- end #675

    # --- #24 skip imported
    async def _imported(self, source_type: str, source_id: uuid.UUID) -> bool:
        """The source came in through an open-balance import, so its voucher is already in the
        customer's Tally books. Only sources an import can create are looked up (one indexed
        query); any other source type is never imported."""
        subject = IMPORTED_SUBJECTS.get(source_type)
        if subject is None:
            return False
        return await self._r.sources.is_imported(subject.value, source_id)

    async def _skip_imported(self, existing: TallySyncItem | None) -> TallySyncItem | None:
        """An imported record gets no sync item. One queued before this rule is dropped while it
        is unsent; one already with the bridge or in Tally is left alone for the accountant."""
        if existing is None:
            return None
        if _maybe_in_tally(existing):
            _warn_already_sent(existing)
            return existing
        if existing.status in UNSENT:
            existing.status = TallySyncStatus.CANCELLED.value
            existing.error_code = IMPORTED_OPENING_BALANCE
            existing.error_message = copy.TALLY_SYNC_ERRORS[IMPORTED_OPENING_BALANCE]
            existing.updated_by = self._ctx.actor_id
            await self._r.items.flush()
            return None
        return existing

    def _imported_resolution(self, item: TallySyncItem, kind: SyncKind) -> ResolvedError:
        """How `build` settles a voucher item of an imported record. One a bridge already took
        without reporting back may be in Tally, so a person checks Tally's Day Book (the usual
        in-doubt choices: mark it as already in Tally, or retry, which then drops it)."""
        if _maybe_in_tally(item):
            _warn_already_sent(item)
            return ResolvedError(
                TallySyncStatus.NEEDS_ATTENTION,
                IN_DOUBT,
                copy.TALLY_SYNC_ERRORS[IN_DOUBT].format(what=what(kind, item.source_ref)),
            )
        return ResolvedError(
            TallySyncStatus.CANCELLED,
            IMPORTED_OPENING_BALANCE,
            copy.TALLY_SYNC_ERRORS[IMPORTED_OPENING_BALANCE],
        )


def _maybe_in_tally(item: TallySyncItem) -> bool:
    """The item's voucher may already be in Tally: it succeeded, a bridge has it, the bridge
    sent it but never got an answer (`in_doubt`), or a lease ran out without a report (failed
    `lease_expired`, or back in the queue with attempts and no reason). Dropping such an item
    would hide a possible second voucher from the accountant."""
    if item.status in (TallySyncStatus.SUCCEEDED.value, TallySyncStatus.LEASED.value):
        return True
    if item.error_code in MAYBE_SENT_CODES:
        return True
    return (
        item.status == TallySyncStatus.PENDING.value
        and item.attempts > 0
        and item.error_code is None
    )


def _warn_already_sent(item: TallySyncItem) -> None:
    _log.warning(
        "tally_imported_record_already_sent",
        item_id=str(item.id),
        status=item.status,
        error_code=item.error_code,
        source_type=item.source_type,
        source_id=str(item.source_id),
    )


# --- #24 skip imported. Imports are local so the module's import block stays as it was.
from app.core.integration_constants import ImportedSubject  # noqa: E402
from app.core.logging import get_logger  # noqa: E402

_log = get_logger("tally.engine")
# The reason an item for an imported record is resolved without the bridge.
IMPORTED_OPENING_BALANCE = "imported_opening_balance"
# Why a note or receipt against an imported invoice waits for a person (amended AC2).
INVOICE_IMPORTED = "invoice_imported"
# Reasons after which an item may already be in Tally although it is not `succeeded`.
IN_DOUBT = "in_doubt"
MAYBE_SENT_CODES = frozenset({IN_DOUBT, "lease_expired"})
# Engine source type -> the open-balance import's subject type (ADR 0112 §7). Only invoices: no
# import creates credit/debit notes or payment allocations.
IMPORTED_SUBJECTS: dict[str, ImportedSubject] = {INVOICE: ImportedSubject.INVOICE}
# Kinds the `build` guard checks. Note and receipt kinds are listed for defence in depth, but
# their sources (notes, allocations) are never imported; they are stopped in `_bill` instead.
VOUCHER_KINDS = frozenset(
    {
        SyncKind.SALES_VOUCHER,
        SyncKind.CREDIT_NOTE_VOUCHER,
        SyncKind.DEBIT_NOTE_VOUCHER,
        SyncKind.RECEIPT_VOUCHER,
    }
)
# --- end #24 skip imported
