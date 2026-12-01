"""`open_realisations`: one row per realisation entry whose payment came before the workspace
started (ADR 0112, 0114 §3).

Created through `RealisationService.open_balance`: the invoice (by its number, imported earlier),
the amount and date realised, the pack stage reached (by its code or name; not the last, a
complete entry isn't open) and the export declaration. What an invoice's entries realise never
exceeds what was settled of it before the import, across the file too. The same invoice,
declaration, amount and date as an existing entry (or an earlier row) is a duplicate.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.payment_constants import InvoiceStatus
from app.packs.base import RealisationScheme
from app.packs.registry import get_pack
from app.repositories.imports import InvoiceFact
from app.schemas.payments import RealisationOpening
from app.services.imports.importers import RecordMarker, Values, _Importer
from app.services.imports.kinds import spec_for
from app.services.imports.opening.context import OpeningContext, Realisations
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import InvoiceDirectory, WorkspaceFacts, number_key
from app.services.imports.parsing import parse_words
from app.services.imports.values import RowError, row_error, validated
from app.services.payments.money import fmt

F = ImportField


@dataclass(frozen=True, slots=True)
class RealisationKey:
    id: uuid.UUID | None
    invoice_id: uuid.UUID
    invoice_ref: str
    declaration: str
    amount: Decimal
    realised_on: date
    row: int | None = None

    @property
    def label(self) -> str:
        return f"{self.invoice_ref} {self.amount.normalize():f} on {self.realised_on:%d/%m/%Y}"


@dataclass
class RealisationRow:
    entry: RealisationOpening | None = None
    invoice: InvoiceFact | None = None
    errors: list[RowError] = field(default_factory=list)


def stage_words(scheme: RealisationScheme) -> dict[str, str]:
    """A pack's stages by code and name, spaces ignored ("e-BRC filed" = "ebrc_filed")."""
    words: dict[str, str] = {}
    for stage in scheme.stages:
        for text in (stage.code, stage.name):
            words[parse_words(text).replace(" ", "")] = stage.code
    return words


class OpenRealisationImporter(_Importer[RealisationRow, RealisationKey]):
    def __init__(
        self, ctx: OpeningContext, realisations: Realisations, marker: RecordMarker
    ) -> None:
        super().__init__(spec_for(ImportKind.OPEN_REALISATIONS))
        self._ctx = ctx
        self._target = realisations
        self._marker = marker
        self._invoices = InvoiceDirectory(())
        self._workspace: WorkspaceFacts | None = None
        # What earlier rows of this pass take of each invoice's unrealised opening amount.
        self._taken: dict[uuid.UUID, Decimal] = defaultdict(Decimal)

    async def load(self) -> None:
        self._workspace = await self._ctx.workspace()
        invoices = await self._ctx.lookup.invoices()
        self._invoices = InvoiceDirectory(invoices)
        refs = {i.id: i.ref for i in invoices}
        self._taken = defaultdict(Decimal)
        self._keys = [
            RealisationKey(
                id=r.id,
                invoice_id=r.invoice_id,
                invoice_ref=refs.get(r.invoice_id, ""),
                declaration=number_key(r.declaration_ref or ""),
                amount=r.amount,
                realised_on=r.realised_on,
            )
            for r in await self._ctx.lookup.realisations()
        ]

    def check(self, values: Values) -> RealisationRow:
        ws = self._workspace
        assert ws is not None
        reader = RowReader(values)
        out = RealisationRow(errors=reader.errors)
        invoice = self._invoice(reader)
        scheme = None
        if invoice is not None:
            scheme = get_pack(ws.country).realisation_for(TradeDirection(invoice.trade_direction))
            if scheme is None:
                reader.fail(F.INVOICE_NUMBER, "invoice_direction", invoice=invoice.ref)
        currency = invoice.currency if invoice is not None else None
        amount = reader.amount(F.REALISED_AMOUNT, currency, required=True)
        realised_on = reader.date(F.REALISED_ON, required=True)
        reference = reader.text(F.PAYMENT_REFERENCE, max_len=120)
        stage = self._stage(reader, scheme)
        stage_reference = reader.text(F.STAGE_REFERENCE, max_len=120)
        stage_date = reader.date(F.STAGE_DATE)
        declaration = reader.text(F.DECLARATION_NUMBER, max_len=64)
        declared_on = reader.date(F.DECLARATION_DATE)
        if invoice is not None and amount is not None:
            available = invoice.unrealised_opening - self._taken[invoice.id]
            if amount > available:
                reader.fail(
                    F.REALISED_AMOUNT,
                    "invoice_not_settled",
                    available=fmt(max(available, Decimal(0)), invoice.currency),
                    invoice=invoice.ref,
                )
        if reader.errors or invoice is None or None in (amount, realised_on, stage):
            return out
        out.invoice = invoice
        out.entry = validated(
            RealisationOpening,
            {
                "invoice_id": invoice.id,
                "amount": amount,
                "realised_on": realised_on,
                "payment_reference": reference,
                "stage": stage,
                "stage_reference": stage_reference,
                "stage_date": stage_date,
                "declaration_ref": declaration,
                "declaration_date": declared_on,
            },
            reader.errors,
            {},
            F.INVOICE_NUMBER,
        )
        return out

    def _invoice(self, reader: RowReader) -> InvoiceFact | None:
        number = reader.text(F.INVOICE_NUMBER, required=True, max_len=64)
        if number is None:
            return None
        found = self._invoices.resolve(number, F.INVOICE_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        if found.status in (InvoiceStatus.CANCELLED, InvoiceStatus.DRAFT):
            reader.fail(F.INVOICE_NUMBER, "invoice_cancelled", invoice=found.ref)
            return None
        return found

    @staticmethod
    def _stage(reader: RowReader, scheme: RealisationScheme | None) -> str | None:
        if not reader.has(F.REALISATION_STAGE):
            reader.fail(F.REALISATION_STAGE, "required")
            return None
        if scheme is None:
            return None
        raw = reader.values[F.REALISATION_STAGE].strip()
        code = stage_words(scheme).get(parse_words(raw).replace(" ", ""))
        if code is None:
            names = ", ".join(s.name for s in scheme.stages[:-1])
            reader.fail(F.REALISATION_STAGE, "stage_unknown", value=raw, stages=names)
            return None
        if code == scheme.stages[-1].code:
            reader.fail(F.REALISATION_STAGE, "stage_complete", value=raw)
            return None
        return code

    def errors(self, row: RealisationRow) -> list[RowError]:
        if row.errors or row.entry is not None:
            return row.errors
        return [row_error(None, "row_invalid")]

    def key(
        self, row: RealisationRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> RealisationKey:
        assert row.entry is not None
        assert row.invoice is not None
        return RealisationKey(
            id=entity_id,
            invoice_id=row.entry.invoice_id,
            invoice_ref=row.invoice.ref,
            declaration=number_key(row.entry.declaration_ref or ""),
            amount=row.entry.amount,
            realised_on=row.entry.realised_on,
            row=row_number,
        )

    def find(self, key: RealisationKey) -> tuple[RealisationKey, str] | None:
        for other in self._keys:
            same = (other.invoice_id, other.declaration, other.amount, other.realised_on) == (
                key.invoice_id,
                key.declaration,
                key.amount,
                key.realised_on,
            )
            if same:
                return other, "realisation"
        return None

    def accepted(self, row: RealisationRow) -> None:
        if row.entry is not None:
            self._taken[row.entry.invoice_id] += row.entry.amount

    async def create(self, row: RealisationRow) -> uuid.UUID:
        assert row.entry is not None
        return (await self._target.open_balance(row.entry)).id

    async def created(self, row: RealisationRow, entity_id: uuid.UUID, row_number: int) -> None:
        await self._marker.mark(ImportedSubject.REALISATION, entity_id, [row_number])
