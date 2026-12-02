"""`open_lcs`: one row per letter of credit in use when the workspace started (ADR 0112, 0114 §4).

Created through `LetterOfCreditService.create` with the terms entered by hand, what was drawn and
settled before, links to its order and shipment, then the legal lifecycle moves to its status. An
LC number that exists (or an earlier row of the file) is a duplicate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.rules_constants import LCStatus, ShipmentTerm
from app.rules.lc.utilisation import utilisation
from app.schemas.letter_of_credit import LCCreate, LCOpening
from app.services.imports.importers import RecordMarker, Values, _Importer
from app.services.imports.kinds import spec_for
from app.services.imports.opening.context import LettersOfCredit, OpeningContext
from app.services.imports.opening.invoices import NumberKey
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import OrderDirectory, ShipmentDirectory, number_key
from app.services.imports.values import RowError, row_error, validated
from app.services.payments.money import fmt

F = ImportField

LC_STATUSES = {
    "received": LCStatus.RECEIVED, "under review": LCStatus.UNDER_REVIEW,
    "in review": LCStatus.UNDER_REVIEW, "review": LCStatus.UNDER_REVIEW,
    "amendment requested": LCStatus.AMENDMENT_REQUESTED, "accepted": LCStatus.ACCEPTED,
    "active": LCStatus.ACCEPTED, "open": LCStatus.ACCEPTED, "utilized": LCStatus.UTILIZED,
    "utilised": LCStatus.UTILIZED, "fully utilized": LCStatus.UTILIZED,
    "fully utilised": LCStatus.UTILIZED,
}  # fmt: skip
PARTIAL_TERMS = {
    "allowed": ShipmentTerm.ALLOWED, "yes": ShipmentTerm.ALLOWED, "permitted": ShipmentTerm.ALLOWED,
    "not allowed": ShipmentTerm.NOT_ALLOWED, "no": ShipmentTerm.NOT_ALLOWED,
    "prohibited": ShipmentTerm.NOT_ALLOWED, "conditional": ShipmentTerm.CONDITIONAL,
}  # fmt: skip


@dataclass
class LCRow:
    lc: LCCreate | None = None
    opening: LCOpening | None = None
    errors: list[RowError] = field(default_factory=list)


class OpenLCImporter(_Importer[LCRow, NumberKey]):
    def __init__(self, ctx: OpeningContext, lcs: LettersOfCredit, marker: RecordMarker) -> None:
        super().__init__(spec_for(ImportKind.OPEN_LCS))
        self._ctx = ctx
        self._target = lcs
        self._marker = marker
        self._orders = OrderDirectory((), ())
        self._shipments = ShipmentDirectory(())

    async def load(self) -> None:
        self._orders = OrderDirectory(
            await self._ctx.lookup.orders(), await self._ctx.lookup.order_lines()
        )
        self._shipments = ShipmentDirectory(await self._ctx.lookup.shipments())
        self._keys = [NumberKey(i, n) for i, n in await self._ctx.lookup.lc_numbers()]

    def check(self, values: Values) -> LCRow:
        reader = RowReader(values)
        out = LCRow(errors=reader.errors)
        number = reader.text(F.LC_NUMBER, required=True, max_len=35)
        applicant = reader.text(F.APPLICANT, max_len=2000)
        bank = reader.text(F.ISSUING_BANK, max_len=2000)
        currency = reader.currency(F.CURRENCY, required=True)
        amount = reader.amount(F.LC_AMOUNT, currency, required=True)
        plus = reader.percent(F.TOLERANCE_PLUS)
        minus = reader.percent(F.TOLERANCE_MINUS)
        issued = reader.date(F.ISSUE_DATE)
        expiry = reader.date(F.EXPIRY_DATE, required=True)
        latest = reader.date(F.LATEST_SHIP_DATE)
        for target, day in ((F.ISSUE_DATE, issued), (F.LATEST_SHIP_DATE, latest)):
            if day is not None and expiry is not None and day > expiry:
                reader.fail(target, "date_order", other=f"after the expiry ({expiry:%d/%m/%Y})")
        place = reader.text(F.EXPIRY_PLACE, max_len=100)
        days = reader.whole(F.PRESENTATION_DAYS, 0, 365)
        partial = reader.choice(
            F.PARTIAL_SHIPMENTS, PARTIAL_TERMS, choices="allowed, not allowed or conditional."
        )
        drawn = reader.amount(F.DRAWN_AMOUNT, currency, allow_zero=True) or Decimal(0)
        settled = reader.amount(F.SETTLED_AMOUNT, currency, allow_zero=True) or Decimal(0)
        if settled > drawn:
            reader.fail(F.SETTLED_AMOUNT, "settled_above_drawn")
        if amount is not None and currency is not None:
            maximum = utilisation(
                amount=amount,
                currency=currency,
                tolerance_plus_pct=plus or Decimal(0),
                tolerance_minus_pct=minus or Decimal(0),
                partial_shipments=partial,
                drawn=Decimal(0),
                settled=Decimal(0),
            ).maximum
            if drawn > maximum:
                reader.fail(F.DRAWN_AMOUNT, "drawn_above_maximum", maximum=fmt(maximum, currency))
        status = reader.choice(
            F.LC_STATUS,
            LC_STATUSES,
            choices="received, under review, amendment requested, accepted or utilized.",
        )
        order_id = self._link_order(reader)
        shipment_id = self._link_shipment(reader)
        if reader.errors or None in (number, currency, amount, expiry):
            return out
        out.lc = validated(
            LCCreate,
            {
                "lc_number": number,
                "applicant": applicant,
                "issuing_bank": bank,
                "currency": currency,
                "amount": amount,
                "tolerance_plus_pct": plus,
                "tolerance_minus_pct": minus,
                "issue_date": issued,
                "expiry_date": expiry,
                "expiry_place": place,
                "latest_shipment_date": latest,
                "presentation_days": days,
                "partial_shipments": partial,
                "sales_order_id": order_id,
                "shipment_id": shipment_id,
                "status": LCStatus.RECEIVED,
            },
            reader.errors,
            {"lc_number": F.LC_NUMBER, "expiry_place": F.EXPIRY_PLACE},
            F.LC_NUMBER,
        )
        out.opening = validated(
            LCOpening,
            {
                "drawn": drawn,
                "settled": settled,
                "status": status or LCStatus.ACCEPTED,
                "reason": f"Opening balance imported from {self._ctx.filename}"[:1000],
            },
            reader.errors,
            {"drawn": F.DRAWN_AMOUNT, "settled": F.SETTLED_AMOUNT, "status": F.LC_STATUS},
            F.LC_STATUS,
        )
        return out

    def _link_order(self, reader: RowReader) -> uuid.UUID | None:
        if not reader.has(F.ORDER_NUMBER):
            return None
        found = self._orders.resolve(reader.values[F.ORDER_NUMBER], F.ORDER_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        return found.id

    def _link_shipment(self, reader: RowReader) -> uuid.UUID | None:
        if not reader.has(F.SHIPMENT_NUMBER):
            return None
        found = self._shipments.resolve(reader.values[F.SHIPMENT_NUMBER], F.SHIPMENT_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        return found.id

    def errors(self, row: LCRow) -> list[RowError]:
        if row.errors or (row.lc is not None and row.opening is not None):
            return row.errors
        return [row_error(None, "row_invalid")]

    def key(self, row: LCRow, *, entity_id: uuid.UUID | None, row_number: int | None) -> NumberKey:
        assert row.lc is not None
        assert row.lc.lc_number is not None
        return NumberKey(entity_id, row.lc.lc_number, row=row_number)

    def find(self, key: NumberKey) -> tuple[NumberKey, str] | None:
        wanted = number_key(key.number)
        for other in self._keys:
            if number_key(other.number) == wanted:
                return other, "lc_number"
        return None

    async def create(self, row: LCRow) -> uuid.UUID:
        assert row.lc is not None
        assert row.opening is not None
        return (await self._target.create(row.lc, opening=row.opening)).id

    async def created(self, row: LCRow, entity_id: uuid.UUID, row_number: int) -> None:
        await self._marker.mark(ImportedSubject.LETTER_OF_CREDIT, entity_id, [row_number])
