"""Records to government file inputs (ADR 0396), and the generic completeness check.

The assembler reads an invoice or a shipment with its seller (the record's legal entity, as
compose prints it), buyer, lines, customs declaration and inland transport, and returns plain
`GovFileInput` values; packs never see ORM models. An invoice's lines are its shipment's lines,
else its sales order's (invoices hold no lines of their own).

An invoice takes those lines only when they are its own (ADR 0396 decision 11a): the shipment or
order carries no other live invoice, the lines are in the invoice's currency, and their amounts
add up to the invoice total within one minor unit of the currency per line. Otherwise the record
gets a `lines_not_reconciled` problem instead of a wrong file.

`missing_fields` walks a kind's dotted `required_fields` paths (`buyer.address.line1`,
`lines[].hs_code`) over an input: a value is missing when it is None, blank or an empty list.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.core import copy
from app.core.payment_constants import InvoiceStatus
from app.core.shipment_constants import ShipmentStatus
from app.models.customs import CustomsDeclaration
from app.models.entity import LegalEntity
from app.models.inland_trip import InlandTrip
from app.models.orders import SalesOrderLine
from app.models.payments import Invoice
from app.models.shipment import Shipment, ShipmentLine
from app.packs.gov_files import (
    GovFileAddress,
    GovFileDeclaration,
    GovFileInput,
    GovFileInputProblem,
    GovFileKind,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileTaxId,
    GovFileTransport,
)
from app.repositories.entity import LegalEntityRepository
from app.repositories.gov_file import GovFileRepository
from app.services.compose.context import PartySnap
from app.services.compose.loader import SnapshotLoader
from app.validators.iso import minor_units

# Every record is identified by our number for it; a draft invoice has none yet.
ALWAYS_REQUIRED = ("ref",)
_UNIT_VALUE = Decimal("0.0001")


# ---------------------------------------------------------------- completeness (pure)


def _blank(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return isinstance(value, tuple | list) and not value


def _walk(value: object, parts: Sequence[str], done: str) -> builtins.list[str]:
    """The missing paths under `value` for the rest of a path (`parts`), `done` being the path
    walked so far."""
    if not parts:
        return [done] if _blank(value) else []
    if value is None:
        # An absent block (no buyer, no declaration): the field asked for is missing.
        return [".".join([done, *parts])]
    part, rest = parts[0], parts[1:]
    name = part.removesuffix("[]")
    here = f"{done}.{name}" if done else name
    child = getattr(value, name)
    if not part.endswith("[]"):
        return _walk(child, rest, here)
    items = tuple(child or ())
    if not items:
        return [here]
    whole = f"{here}[]" + "".join(f".{p}" for p in rest)
    return [whole] if any(_walk(item, rest, "x") for item in items) else []


def missing_fields(inp: object, paths: Iterable[str]) -> tuple[str, ...]:
    """The required paths `inp` lacks, in the order given, each once. A field of an absent block
    (no declaration) is reported as asked (`declaration.number`); an empty list reports the list
    (`lines`); a list item lacking the field reports the item path (`lines[].hs_code`)."""
    found: dict[str, None] = {}
    for path in paths:
        for missing in _walk(inp, path.split("."), ""):
            found[missing] = None
    return tuple(found)


@dataclass(frozen=True, slots=True)
class Assembled:
    """One record's input, with what completeness needs beyond the input."""

    input: GovFileInput
    cancelled: bool
    # Why the lines taken from the shipment or order aren't this invoice's (None: they are).
    lines_problem: str | None = None


LINES_NOT_RECONCILED = "lines_not_reconciled"


def problems_for(
    records: Sequence[Assembled], kind: GovFileKind, cancelled_message: str
) -> builtins.list[GovFileInputProblem]:
    """The records the kind can't be built from: cancelled ones, those missing a required field,
    then the kind's own cross-field `check` over the complete ones (one problem per record)."""
    problems: dict[uuid.UUID, GovFileInputProblem] = {}
    complete: builtins.list[GovFileInput] = []
    for record in records:
        missing = missing_fields(record.input, (*ALWAYS_REQUIRED, *kind.required_fields))
        if record.cancelled or missing:
            problems[record.input.record_id] = GovFileInputProblem(
                record_id=record.input.record_id,
                missing=missing,
                message=cancelled_message if record.cancelled else None,
            )
        elif record.lines_problem is not None:
            problems[record.input.record_id] = GovFileInputProblem(
                record_id=record.input.record_id,
                message=record.lines_problem,
                code=LINES_NOT_RECONCILED,
            )
        else:
            complete.append(record.input)
    if kind.check is not None and complete:
        for problem in kind.check(tuple(complete)):
            problems.setdefault(problem.record_id, problem)
    order = {r.input.record_id: n for n, r in enumerate(records)}
    return sorted(problems.values(), key=lambda p: order.get(p.record_id, len(order)))


# ---------------------------------------------------------------- assembling (reads)


def _party(snap: PartySnap | None) -> GovFileParty | None:
    if snap is None:
        return None
    address = snap.address
    return GovFileParty(
        name=snap.name,
        country=snap.country,
        address=GovFileAddress(
            line1=address.line1,
            line2=address.line2,
            city=address.city or None,
            region=address.region,
            postal_code=address.postal_code,
            country=address.country,
        )
        if address is not None
        else None,
        tax_ids=tuple(GovFileTaxId(type=t.type, value=t.value) for t in snap.tax_ids),
    )


def _shipment_line(line: ShipmentLine) -> GovFileLine:
    unit_value = (
        (line.value_amount / line.quantity).quantize(_UNIT_VALUE)
        if line.value_amount is not None and line.quantity
        else None
    )
    return GovFileLine(
        position=line.line_no,
        description=line.description,
        hs_code=line.hs_code,
        quantity=line.quantity,
        unit=line.quantity_unit,
        unit_value=unit_value,
        amount=line.value_amount,
        currency=line.value_currency,
        tax_rate_pct=line.tax_rate_pct,  # --- #640 line tax rate
    )


def reconcile(
    lines: Sequence[GovFileLine],
    *,
    currency: str,
    total: Decimal,
    shared: bool,
    source_currency: str | None = None,
) -> str | None:
    """Why `lines` (a shipment's or an order's) aren't the invoice's own, or None when they are."""
    if not lines:
        return None
    if shared:
        return copy.GOV_FILES["lines_shared"]
    currencies = {c for c in (source_currency, *(x.currency for x in lines)) if c}
    if currencies - {currency}:
        other = sorted(currencies - {currency})[0]
        return copy.GOV_FILES["lines_currency"].format(lines=other, invoice=currency)
    amounts = [x.amount for x in lines]
    if any(a is None for a in amounts):
        return copy.GOV_FILES["lines_no_value"]
    digits = minor_units(currency)
    unit = Decimal(1).scaleb(-(2 if digits is None else digits))
    summed = sum((a for a in amounts if a is not None), Decimal(0))
    if abs(summed - total) > unit * len(lines):
        return copy.GOV_FILES["lines_total"].format(lines=summed, invoice=total)
    return None


def _order_line(line: SalesOrderLine, hs_code: str | None, currency: str) -> GovFileLine:
    return GovFileLine(
        position=line.line_no,
        description=line.description,
        hs_code=hs_code,
        quantity=line.quantity,
        unit=line.unit,
        unit_value=line.unit_price,
        amount=line.line_total if line.line_total is not None else line.line_amount,
        currency=currency,
        tax_rate_pct=line.tax_rate_pct,  # --- #640 line tax rate
    )


def _declaration(row: CustomsDeclaration | None) -> GovFileDeclaration | None:
    if row is None:
        return None
    return GovFileDeclaration(
        type_code=row.type_code,
        number=row.number,
        date=row.declaration_date,
        customs_office=row.customs_office,
    )


def _transport(shipment: Shipment | None, trip: InlandTrip | None) -> GovFileTransport | None:
    if shipment is None:
        return None
    return GovFileTransport(
        mode=shipment.mode,
        origin_country=shipment.origin_country,
        destination_country=shipment.destination_country,
        vehicle_number=trip.vehicle_number if trip is not None else None,
        transporter_name=trip.transporter_name if trip is not None else None,
        # --- #639 the trip's destination address
        to_postal_code=trip.to_postal_code if trip is not None else None,
        to_region=trip.to_region if trip is not None else None,
        distance_km=trip.distance_km if trip is not None else None,
    )


class InputAssembler:
    """Reads the records a run names and returns their inputs (a few queries per run, plus one
    per distinct party and seller)."""

    def __init__(
        self,
        records: GovFileRepository,
        entities: LegalEntityRepository,
        loader: SnapshotLoader,
    ) -> None:
        self._records = records
        self._entities = entities
        self._loader = loader
        self._parties: dict[uuid.UUID, GovFileParty | None] = {}
        self._sellers: dict[tuple[uuid.UUID | None, uuid.UUID | None], GovFileParty | None] = {}

    async def entity_of(
        self, entity_ids: Iterable[uuid.UUID | None]
    ) -> dict[uuid.UUID | None, LegalEntity]:
        """The legal entity of each id (None or unknown: the workspace's default entity)."""
        ids = list(entity_ids)
        wanted = {i for i in ids if i is not None}
        found: dict[uuid.UUID | None, LegalEntity] = {
            k: v for k, v in (await self._entities.by_ids(list(wanted))).items()
        }
        unresolved = [i for i in ids if i not in found]
        if unresolved:
            default = await self._entities.default()
            for entity_id in unresolved:
                found[entity_id] = default
        return found

    async def _buyer(self, party_id: uuid.UUID) -> GovFileParty | None:
        if party_id not in self._parties:
            self._parties[party_id] = _party(await self._loader.party(party_id))
        return self._parties[party_id]

    async def _seller(
        self, shipper_id: uuid.UUID | None, entity_id: uuid.UUID | None
    ) -> GovFileParty | None:
        key = (shipper_id, entity_id)
        if key not in self._sellers:
            self._sellers[key] = _party(await self._loader.seller(shipper_id, entity_id))
        return self._sellers[key]

    async def invoices(
        self, invoices: Sequence[Invoice], entities: dict[uuid.UUID | None, LegalEntity]
    ) -> builtins.list[Assembled]:
        shipment_ids = [i.shipment_id for i in invoices if i.shipment_id is not None]
        shipments = await self._records.shipments(shipment_ids)
        shipment_lines = await self._records.shipment_lines(shipment_ids)
        order_lines = await self._records.order_lines(
            [i.sales_order_id for i in invoices if i.sales_order_id is not None]
        )
        declarations = await self._records.declarations(shipment_ids)
        trips = await self._records.inland_trips(shipment_ids)
        per_shipment, per_order = await self._records.live_invoice_counts(
            shipment_ids=shipment_ids,
            sales_order_ids=[i.sales_order_id for i in invoices if i.sales_order_id is not None],
        )
        out: builtins.list[Assembled] = []
        for invoice in invoices:
            shipment = shipments.get(invoice.shipment_id) if invoice.shipment_id else None
            own = 0 if invoice.status == InvoiceStatus.CANCELLED.value else 1
            # Candidate sources in order: the shipment's lines, then the order's. The first that
            # reconciles with the invoice is used; if none does, the first one's reason stands.
            sources: builtins.list[tuple[tuple[GovFileLine, ...], str | None]] = []
            if shipment is not None:
                ship_lines = tuple(_shipment_line(x) for x in shipment_lines.get(shipment.id, []))
                sources.append(
                    (
                        ship_lines,
                        reconcile(
                            ship_lines,
                            currency=invoice.currency,
                            total=invoice.total_amount,
                            shared=per_shipment.get(shipment.id, 0) - own > 0,
                            source_currency=shipment.value_currency,
                        ),
                    )
                )
            if invoice.sales_order_id is not None:
                so_lines = tuple(
                    _order_line(line, hs, so_currency)
                    for line, hs, so_currency in order_lines.get(invoice.sales_order_id, [])
                )
                sources.append(
                    (
                        so_lines,
                        reconcile(
                            so_lines,
                            currency=invoice.currency,
                            total=invoice.total_amount,
                            shared=per_order.get(invoice.sales_order_id, 0) - own > 0,
                        ),
                    )
                )
            sources = [s for s in sources if s[0]]
            lines: tuple[GovFileLine, ...] = ()
            lines_problem: str | None = None
            if sources:
                lines, lines_problem = next((s for s in sources if s[1] is None), sources[0])
            entity = entities[invoice.entity_id]
            inp = GovFileInput(
                record_id=invoice.id,
                record_type=GovFileRecordType.INVOICE,
                ref=invoice.ref,
                issue_date=invoice.issue_date,
                currency=invoice.currency,
                total_amount=invoice.total_amount,
                trade_direction=invoice.trade_direction,
                tax_treatment_code=invoice.tax_treatment_code,
                buyer_reference=invoice.buyer_reference,
                seller=await self._seller(None, invoice.entity_id),
                buyer=await self._buyer(invoice.customer_id),
                lines=lines,
                declaration=_declaration(declarations.get(shipment.id) if shipment else None),
                transport=_transport(shipment, trips.get(shipment.id) if shipment else None),
                entity_country=entity.country.strip().upper(),
                # --- #640 line tax rate: the booked rate, 1 `currency` = fx_rate `fx_base_currency`
                fx_rate=invoice.booked_fx_rate,
                fx_base_currency=invoice.booked_base_currency,
            )
            cancelled = invoice.status == InvoiceStatus.CANCELLED.value
            out.append(Assembled(inp, cancelled, lines_problem))
        return out

    async def shipments(
        self, shipments: Sequence[Shipment], entities: dict[uuid.UUID | None, LegalEntity]
    ) -> builtins.list[Assembled]:
        ids = [s.id for s in shipments]
        shipment_lines = await self._records.shipment_lines(ids)
        declarations = await self._records.declarations(ids)
        trips = await self._records.inland_trips(ids)
        out: builtins.list[Assembled] = []
        for shipment in shipments:
            entity = entities[shipment.entity_id]
            inp = GovFileInput(
                record_id=shipment.id,
                record_type=GovFileRecordType.SHIPMENT,
                ref=shipment.ref,
                issue_date=None,
                currency=shipment.value_currency,
                total_amount=shipment.value_amount,
                trade_direction=shipment.trade_direction,
                tax_treatment_code=None,
                buyer_reference=None,
                seller=await self._seller(shipment.shipper_id, shipment.entity_id),
                buyer=await self._buyer(shipment.customer_id),
                lines=tuple(_shipment_line(x) for x in shipment_lines.get(shipment.id, [])),
                declaration=_declaration(declarations.get(shipment.id)),
                transport=_transport(shipment, trips.get(shipment.id)),
                entity_country=entity.country.strip().upper(),
            )
            cancelled = shipment.status == ShipmentStatus.CANCELLED.value
            out.append(Assembled(inp, cancelled))
        return out


__all__ = [
    "ALWAYS_REQUIRED",
    "Assembled",
    "InputAssembler",
    "missing_fields",
    "problems_for",
]
