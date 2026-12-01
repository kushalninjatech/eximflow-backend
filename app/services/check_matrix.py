"""Build a shipment's field matrix for the check engine (BUILD_PROMPT §8.6 step 1, ADR 0033).

Sources: `MASTER` (the shipment, its lines and containers), `BOOKING` (the current booking and
its containers), and every current document of the shipment under its type code (`#2`, `#3` for
further documents of one type). Document values are the stored canonical fields — what the AI
read (any status: a value still waiting for review is checked too, so nothing slips through
while it waits; ADR 0047) or what a person confirmed or corrected. Pure: ORM rows in, matrix out.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import JsonValue

from app.core.document_constants import OTHER_DOCUMENT_TYPE
from app.models.document import Document, DocumentField
from app.models.product import ProductDGInfo
from app.models.shipment import Booking, Container, Shipment, ShipmentLine
from app.rules.checks.model import FieldData
from app.validators.units import IncompatibleUnitsError, convert, normalize_unit

# Row fields that roll up into a document-level list or mapping.
_ROLLUPS = {
    "equipment.container_number": "container.numbers",
    "equipment.seal_number": "container.seals",
}


@dataclass
class MatrixBuilder:
    fields: dict[str, dict[str, dict[str, object]]] = field(default_factory=dict)
    documents: list[str] = field(default_factory=list)
    document_ids: dict[str, uuid.UUID] = field(default_factory=dict)

    def put(
        self,
        key: str,
        source: str,
        value: FieldData | None,
        *,
        document_id: uuid.UUID | None = None,
        evidence_ref: str | None = None,
    ) -> None:
        if value is None or value == "" or value == [] or value == {}:
            return
        entry: dict[str, object] = {"value": value}
        if document_id is not None:
            entry["document_id"] = document_id
        if evidence_ref:
            entry["evidence_ref"] = evidence_ref[:500]
        self.fields.setdefault(key, {})[source] = entry


def _kg(value: Decimal | None, unit: str | None) -> Decimal | None:
    if value is None:
        return None
    if not unit:
        return value
    code = normalize_unit(unit).value
    if code is None:
        return None
    try:
        return convert(value, code, "KGM")
    except (IncompatibleUnitsError, KeyError):
        return None


def _sum(values: Iterable[Decimal | None]) -> Decimal | None:
    items = list(values)
    if not items or any(v is None for v in items):
        return None
    return sum((v for v in items if v is not None), Decimal(0))


def _plain(d: Decimal) -> str:
    text = format(d.normalize(), "f")
    return text


def add_master(
    b: MatrixBuilder,
    shipment: Shipment,
    lines: Sequence[ShipmentLine],
    containers: Sequence[Container],
    *,
    shipper_name: str | None = None,
    dg: ProductDGInfo | None = None,
) -> None:
    src = "MASTER"
    b.put("consignee.text", src, shipment.consignee_text, evidence_ref="shipments.consignee_text")
    b.put("notify.text", src, shipment.notify_text, evidence_ref="shipments.notify_text")
    b.put("shipper.name", src, shipper_name, evidence_ref="parties.legal_name")
    b.put("transport.pol", src, shipment.pol, evidence_ref="shipments.pol")
    b.put("transport.pod", src, shipment.pod, evidence_ref="shipments.pod")
    b.put("incoterm", src, shipment.incoterm, evidence_ref="shipments.incoterm")
    b.put("invoice.currency", src, shipment.value_currency, evidence_ref="shipments.value_currency")
    if lines:
        b.put("goods.hs_code", src, lines[0].hs_code, evidence_ref="shipment_lines.hs_code")
        gross = _sum(_kg(ln.gross_weight, ln.weight_unit) for ln in lines)
        net = _sum(_kg(ln.net_weight, ln.weight_unit) for ln in lines)
        packages = [ln.packages_count for ln in lines]
        if gross is not None:
            b.put("goods.gross_weight_kg", src, _plain(gross), evidence_ref="shipment_lines")
        if net is not None:
            b.put("goods.net_weight_kg", src, _plain(net), evidence_ref="shipment_lines")
        if all(p is not None for p in packages):
            b.put("goods.packages_count", src, sum(p for p in packages if p is not None))
    if dg is not None:
        b.put("dg.un_number", src, dg.un_number, evidence_ref="product_dg_info.un_number")
        b.put("dg.class", src, dg.imdg_class, evidence_ref="product_dg_info.imdg_class")
    numbers = [c.container_number for c in containers if c.container_number]
    b.put("container.numbers", src, numbers, evidence_ref="containers.container_number")
    seals = [s for c in containers for s in c.seal_numbers]
    b.put("container.seals", src, seals, evidence_ref="containers.seal_numbers")


def add_booking(b: MatrixBuilder, booking: Booking | None, containers: Sequence[Container]) -> None:
    if booking is None:
        return
    src = "BOOKING"
    b.put("booking.number", src, booking.booking_number, evidence_ref="bookings.booking_number")
    b.put("transport.vessel", src, booking.vessel_name, evidence_ref="bookings.vessel_name")
    b.put("transport.voyage", src, booking.voyage_no, evidence_ref="bookings.voyage_no")
    if booking.etd is not None:
        b.put("transport.etd", src, booking.etd.date().isoformat(), evidence_ref="bookings.etd")
    if booking.eta is not None:
        b.put("transport.eta", src, booking.eta.date().isoformat(), evidence_ref="bookings.eta")
    mine = [c for c in containers if c.booking_id == booking.id]
    counts = Counter(c.size_type for c in mine if c.size_type)
    if counts:
        b.put("container.equipment", src, dict(counts), evidence_ref="containers.size_type")
    numbers = [c.container_number for c in mine if c.container_number]
    b.put("container.numbers", src, numbers, evidence_ref="containers.container_number")


def matrix_value(f: DocumentField) -> FieldData | None:
    """The comparable form of a stored field: the normalised value where it is a code, number,
    date or list, the amount of a money value, the number of a quantity, else the text as
    printed."""
    n: JsonValue = f.normalized
    if isinstance(n, dict):
        inner = n.get("value", n.get("amount"))
        if isinstance(inner, str | int):
            return str(inner)
        return f.value_text
    if isinstance(n, list):
        return [str(x) for x in n]
    if isinstance(n, str) and any(c.isspace() for c in n):
        # Multi-word text (names, addresses, descriptions): the check engine's own text
        # normaliser compares legal forms; the stored form has already lost "B.V." vs "B V".
        return f.value_text
    if isinstance(n, bool | int | str):
        return n
    return f.value_text


def source_keys(documents: Sequence[Document], types: dict[uuid.UUID, str]) -> dict[uuid.UUID, str]:
    """`CI`, `CI#2`, ... per document (in creation order), using the type each was read as when
    it was uploaded as OTHER. Documents of no known type are left out."""
    counts: Counter[str] = Counter()
    out: dict[uuid.UUID, str] = {}
    for doc in documents:
        kind = doc.document_type_code
        if kind == OTHER_DOCUMENT_TYPE:
            kind = types.get(doc.id, OTHER_DOCUMENT_TYPE)
        if kind == OTHER_DOCUMENT_TYPE:
            continue
        counts[kind] += 1
        out[doc.id] = kind if counts[kind] == 1 else f"{kind}#{counts[kind]}"
    return out


def add_document(
    b: MatrixBuilder, source: str, doc: Document, fields: Sequence[DocumentField]
) -> None:
    b.documents.append(source)
    b.document_ids[source] = doc.id
    rollups: dict[str, list[str]] = {}
    equipment: Counter[str] = Counter()
    for f in fields:
        ref = f"field:{f.id} status:{f.status}"
        if f.row_index is None:
            b.put(f.field_key, source, matrix_value(f), document_id=doc.id, evidence_ref=ref)
            continue
        target = _ROLLUPS.get(f.field_key)
        value = matrix_value(f)
        if target and isinstance(value, str):
            rollups.setdefault(target, []).append(value)
        if f.field_key == "equipment.type" and isinstance(value, str):
            equipment[value.upper()] += 1
    for key, values in rollups.items():
        if source not in b.fields.get(key, {}):
            b.put(key, source, values, document_id=doc.id, evidence_ref="table rows")
    if equipment and source not in b.fields.get("container.equipment", {}):
        b.put(
            "container.equipment",
            source,
            dict(equipment),
            document_id=doc.id,
            evidence_ref="table rows",
        )
