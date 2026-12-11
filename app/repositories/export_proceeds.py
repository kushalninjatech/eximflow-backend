"""Reads behind the export proceeds countdown per shipping bill (#865, RLS-01). Read-only.

One statement picks the candidate shipping bills; then one batched statement each loads their
sibling declarations, invoices (with customer names), realisation records, live IRM allocations
and realisation requests, so a list costs the same number of statements for 1 or 2000 bills.

Entity scope (ADR 0130): every statement on an entity-scoped model adds `entity_id IN (...)` for
a restricted member (`_in_scope`), as `DashboardRepository` does. Returns plain dataclasses."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.constants import TradeDirection
from app.core.customs_constants import LIVE_DECLARATION_STATUSES
from app.core.payment_constants import InvoiceKind, InvoiceStatus, RealisationStatus
from app.db.entities import entity_scope
from app.models.customs import CustomsDeclaration
from app.models.party import Party
from app.models.payments import Invoice, InwardRemittance, RealisationRecord, RemittanceAllocation
from app.models.realisation_request import RealisationRequest, RealisationRequestInvoice
from app.schemas.realisation_request import RealisationRequestStatus

_LIVE_DECLARATION = tuple(s.value for s in LIVE_DECLARATION_STATUSES)
_NOT_LIVE_INVOICE = (InvoiceStatus.DRAFT.value, InvoiceStatus.CANCELLED.value)
_NAME = func.coalesce(Party.display_name, Party.legal_name)


@dataclass(frozen=True, slots=True)
class DeclarationFact:
    id: uuid.UUID
    number: str
    declaration_date: date | None
    port_code: str | None
    shipment_id: uuid.UUID
    bank_code: str | None


@dataclass(frozen=True, slots=True)
class SiblingFact:
    """A live export declaration of a shipment (to tell shared shipments and the first one)."""

    id: uuid.UUID
    shipment_id: uuid.UUID
    declaration_date: date | None


@dataclass(frozen=True, slots=True)
class InvoiceFact:
    id: uuid.UUID
    ref: str | None
    shipment_id: uuid.UUID | None
    entity_id: uuid.UUID
    customer_id: uuid.UUID
    customer_name: str | None
    issue_date: date
    currency: str
    total_amount: Decimal
    outstanding_amount: Decimal
    status: str


@dataclass(frozen=True, slots=True)
class RecordFact:
    id: uuid.UUID
    invoice_id: uuid.UUID
    payment_id: uuid.UUID | None
    pack_code: str
    currency: str
    amount: Decimal
    realised_on: date
    current_stage: str
    status: str
    deadline: date | None
    certificate_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class AllocationFact:
    remittance_id: uuid.UUID
    reference: str
    invoice_id: uuid.UUID | None
    customs_declaration_id: uuid.UUID | None
    currency: str
    amount: Decimal
    remittance_date: date


@dataclass(frozen=True, slots=True)
class RequestFact:
    id: uuid.UUID
    ref: str
    kind: str
    status: str
    extended_deadline: date | None
    invoice_ids: tuple[uuid.UUID, ...]


class ExportProceedsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _in_scope(self, *models: Any) -> builtins.list[ColumnElement[bool]]:
        """`entity_id IN (...)` on each entity-scoped model for a restricted member (#101)."""
        scope = entity_scope(self.db.sync_session)
        if scope is None:
            return []
        allowed = sorted(scope)
        return [m.entity_id.in_(allowed) for m in models]

    def _live_export(self, country: str) -> builtins.list[ColumnElement[bool]]:
        return [
            CustomsDeclaration.trade_direction == TradeDirection.EXPORT.value,
            CustomsDeclaration.status.in_(_LIVE_DECLARATION),
            CustomsDeclaration.number.is_not(None),
            CustomsDeclaration.country == country,
            *self._in_scope(CustomsDeclaration),
        ]

    def _live_invoices(self) -> builtins.list[ColumnElement[bool]]:
        return [
            Invoice.kind == InvoiceKind.COMMERCIAL.value,
            Invoice.trade_direction == TradeDirection.EXPORT.value,
            Invoice.status.not_in(_NOT_LIVE_INVOICE),
            *self._in_scope(Invoice),
        ]

    @staticmethod
    def _declaration(row: Any, bank_field: str | None) -> DeclarationFact:
        data = row.data or {}
        raw = data.get(bank_field) if bank_field else None
        return DeclarationFact(
            id=row.id,
            number=row.number,
            declaration_date=row.declaration_date,
            port_code=row.customs_office,
            shipment_id=row.shipment_id,
            bank_code=str(raw) if raw not in (None, "") else None,
        )

    async def candidates(
        self,
        *,
        country: str,
        bank_field: str | None,
        bank_code: str | None,
        shipment_id: uuid.UUID | None,
        limit: int,
    ) -> builtins.list[DeclarationFact]:
        """Live export shipping bills that may still be open: no live export commercial invoice
        on the shipment yet, or one with money outstanding or an open realisation record.
        Oldest first, at most `limit` rows."""
        on_shipment = Invoice.shipment_id == CustomsDeclaration.shipment_id
        any_invoice = exists().where(on_shipment, *self._live_invoices())
        owed = exists().where(on_shipment, Invoice.outstanding_amount > 0, *self._live_invoices())
        open_record = exists().where(
            RealisationRecord.invoice_id == Invoice.id,
            RealisationRecord.status == RealisationStatus.OPEN.value,
            on_shipment,
            *self._live_invoices(),
        )
        # --- #884 bank confirmation: a bill the bank still shows open stays a candidate.
        bank_open = exists().where(
            _BankConfirmation.customs_declaration_id == CustomsDeclaration.id,
            _BankConfirmation.bank_status == _BANK_OPEN,
            *self._in_scope(_BankConfirmation),
        )
        # --- end #884
        where = [*self._live_export(country), or_(~any_invoice, owed, open_record, bank_open)]
        if shipment_id is not None:
            where.append(CustomsDeclaration.shipment_id == shipment_id)
        if bank_code is not None:
            if bank_field is None:
                return []
            where.append(CustomsDeclaration.data[bank_field].astext == bank_code)
        stmt = (
            select(
                CustomsDeclaration.id,
                CustomsDeclaration.number,
                CustomsDeclaration.declaration_date,
                CustomsDeclaration.customs_office,
                CustomsDeclaration.shipment_id,
                CustomsDeclaration.data,
            )
            .where(*where)
            .order_by(CustomsDeclaration.declaration_date, CustomsDeclaration.id)
            .limit(limit)
        )
        return [self._declaration(r, bank_field) for r in (await self.db.execute(stmt)).all()]

    async def declaration(
        self, declaration_id: uuid.UUID, *, country: str, bank_field: str | None
    ) -> DeclarationFact | None:
        """One live export shipping bill of the tenant's country (open or closed)."""
        stmt = select(
            CustomsDeclaration.id,
            CustomsDeclaration.number,
            CustomsDeclaration.declaration_date,
            CustomsDeclaration.customs_office,
            CustomsDeclaration.shipment_id,
            CustomsDeclaration.data,
        ).where(CustomsDeclaration.id == declaration_id, *self._live_export(country))
        row = (await self.db.execute(stmt)).first()
        return self._declaration(row, bank_field) if row is not None else None

    async def siblings(
        self, shipment_ids: Sequence[uuid.UUID], *, country: str
    ) -> builtins.list[SiblingFact]:
        if not shipment_ids:
            return []
        stmt = select(
            CustomsDeclaration.id,
            CustomsDeclaration.shipment_id,
            CustomsDeclaration.declaration_date,
        ).where(CustomsDeclaration.shipment_id.in_(shipment_ids), *self._live_export(country))
        return [SiblingFact(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()]

    async def invoices(self, shipment_ids: Sequence[uuid.UUID]) -> builtins.list[InvoiceFact]:
        if not shipment_ids:
            return []
        stmt = (
            select(
                Invoice.id,
                Invoice.ref,
                Invoice.shipment_id,
                Invoice.entity_id,
                Invoice.customer_id,
                _NAME,
                Invoice.issue_date,
                Invoice.currency,
                Invoice.total_amount,
                Invoice.outstanding_amount,
                Invoice.status,
            )
            .join(Party, Party.id == Invoice.customer_id)
            .where(Invoice.shipment_id.in_(shipment_ids), *self._live_invoices())
            .order_by(Invoice.issue_date, Invoice.id)
        )
        return [
            InvoiceFact(
                id=r[0],
                ref=r[1],
                shipment_id=r[2],
                entity_id=r[3],
                customer_id=r[4],
                customer_name=r[5],
                issue_date=r[6],
                currency=r[7],
                total_amount=Decimal(r[8]),
                outstanding_amount=Decimal(r[9]),
                status=r[10],
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def records(self, invoice_ids: Sequence[uuid.UUID]) -> builtins.list[RecordFact]:
        """Realisation records of the invoices, cancelled ones left out (never counted)."""
        if not invoice_ids:
            return []
        stmt = (
            select(
                RealisationRecord.id,
                RealisationRecord.invoice_id,
                RealisationRecord.payment_id,
                RealisationRecord.pack_code,
                RealisationRecord.currency,
                RealisationRecord.amount,
                RealisationRecord.realised_on,
                RealisationRecord.current_stage,
                RealisationRecord.status,
                RealisationRecord.deadline,
                RealisationRecord.certificate_id,
            )
            .where(
                RealisationRecord.invoice_id.in_(invoice_ids),
                RealisationRecord.status != RealisationStatus.CANCELLED.value,
            )
            .order_by(RealisationRecord.realised_on, RealisationRecord.id)
        )
        return [
            RecordFact(
                id=r[0],
                invoice_id=r[1],
                payment_id=r[2],
                pack_code=r[3],
                currency=r[4],
                amount=Decimal(r[5]),
                realised_on=r[6],
                current_stage=r[7],
                status=r[8],
                deadline=r[9],
                certificate_id=r[10],
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def allocations(
        self, invoice_ids: Sequence[uuid.UUID], declaration_ids: Sequence[uuid.UUID]
    ) -> builtins.list[AllocationFact]:
        """Live (not reversed) IRM allocations to the invoices or to the shipping bills."""
        targets: builtins.list[ColumnElement[bool]] = []
        if invoice_ids:
            targets.append(RemittanceAllocation.invoice_id.in_(invoice_ids))
        if declaration_ids:
            targets.append(RemittanceAllocation.customs_declaration_id.in_(declaration_ids))
        if not targets:
            return []
        stmt = (
            select(
                RemittanceAllocation.remittance_id,
                InwardRemittance.reference,
                RemittanceAllocation.invoice_id,
                RemittanceAllocation.customs_declaration_id,
                InwardRemittance.currency,
                RemittanceAllocation.amount,
                InwardRemittance.remittance_date,
            )
            .join(InwardRemittance, InwardRemittance.id == RemittanceAllocation.remittance_id)
            .where(
                RemittanceAllocation.reversed_at.is_(None),
                or_(*targets),
                *self._in_scope(InwardRemittance),
            )
            .order_by(InwardRemittance.remittance_date, RemittanceAllocation.id)
        )
        return [
            AllocationFact(
                remittance_id=r[0],
                reference=r[1],
                invoice_id=r[2],
                customs_declaration_id=r[3],
                currency=r[4],
                amount=Decimal(r[5]),
                remittance_date=r[6],
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def requests(self, invoice_ids: Sequence[uuid.UUID]) -> builtins.list[RequestFact]:
        """Realisation requests (not withdrawn, not archived) covering any of the invoices."""
        if not invoice_ids:
            return []
        stmt = (
            select(
                RealisationRequest.id,
                RealisationRequest.ref,
                RealisationRequest.kind,
                RealisationRequest.status,
                RealisationRequest.extended_deadline,
                RealisationRequestInvoice.invoice_id,
            )
            .join(
                RealisationRequestInvoice,
                RealisationRequestInvoice.request_id == RealisationRequest.id,
            )
            .where(
                RealisationRequestInvoice.invoice_id.in_(invoice_ids),
                RealisationRequest.status != RealisationRequestStatus.WITHDRAWN.value,
                RealisationRequest.archived_at.is_(None),
                *self._in_scope(RealisationRequest),
            )
            .order_by(RealisationRequest.ref, RealisationRequestInvoice.position)
        )
        found: dict[uuid.UUID, tuple[Any, builtins.list[uuid.UUID]]] = {}
        for r in (await self.db.execute(stmt)).all():
            entry = found.setdefault(r[0], (r, []))
            entry[1].append(r[5])
        return [
            RequestFact(
                id=row[0],
                ref=row[1],
                kind=row[2],
                status=row[3],
                extended_deadline=row[4],
                invoice_ids=tuple(ids),
            )
            for row, ids in found.values()
        ]

    # --- #884 bank confirmation
    async def bank_confirmations(
        self, declaration_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, BankConfirmationFact]:
        """The bank's view recorded per shipping bill, one statement for all of them."""
        if not declaration_ids:
            return {}
        c = _BankConfirmation
        stmt = select(
            c.customs_declaration_id,
            c.bank_status,
            c.confirmed_on,
            c.note,
            c.version,
            c.updated_at,
            c.updated_by,
        ).where(c.customs_declaration_id.in_(declaration_ids), *self._in_scope(c))
        return {
            r[0]: BankConfirmationFact(
                declaration_id=r[0],
                bank_status=r[1],
                confirmed_on=r[2],
                note=r[3],
                version=r[4],
                updated_at=r[5],
                updated_by=r[6],
            )
            for r in (await self.db.execute(stmt)).all()
        }


from datetime import datetime  # noqa: E402

from app.core.export_proceeds_constants import BankProceedsStatus  # noqa: E402
from app.models.proceeds_bank_confirmation import (  # noqa: E402
    ProceedsBankConfirmation as _BankConfirmation,
)

_BANK_OPEN = BankProceedsStatus.OPEN.value


@dataclass(frozen=True, slots=True)
class BankConfirmationFact:
    declaration_id: uuid.UUID
    bank_status: str
    confirmed_on: date
    note: str | None
    version: int
    updated_at: datetime
    updated_by: uuid.UUID | None


# --- end #884
