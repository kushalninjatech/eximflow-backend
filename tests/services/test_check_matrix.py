"""The check workflow's field matrix builder and recipient choice (pure, transient rows)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from app.models.document import Document, DocumentField
from app.models.party import Contact
from app.models.product import ProductDGInfo
from app.models.shipment import Booking, Container, Shipment, ShipmentLine
from app.services.check_matrix import (
    MatrixBuilder,
    add_booking,
    add_document,
    add_master,
    matrix_value,
    source_keys,
)
from app.services.check_workflow_service import pick_contact


def field(
    key: str, value: str | None, normalized: object = None, row: int | None = None
) -> DocumentField:
    return DocumentField(
        id=uuid.uuid4(), field_key=key, row_index=row, value_text=value, normalized=normalized,
        status="needs_review",
    )  # fmt: skip


def test_matrix_value_forms() -> None:
    assert matrix_value(field("w", "12,450 KGS", {"value": "12450", "unit": "KGM"})) == "12450"
    assert matrix_value(field("m", "USD 10", {"amount": "10.0000", "currency": "USD"})) == "10.0000"
    assert matrix_value(field("c", "A, B", ["A", "B"])) == ["A", "B"]
    assert matrix_value(field("h", "5205.23", "520523")) == "520523"
    assert matrix_value(field("n", "500 BALES", 500)) == 500
    assert matrix_value(field("b", "yes", True)) is True
    # Multi-word text keeps its printed form for the engine's own name comparison.
    assert matrix_value(field("t", "Granite B.V.", "GRANITE B V")) == "Granite B.V."
    assert matrix_value(field("p", "Nhava Sheva", None)) == "Nhava Sheva"
    assert matrix_value(field("x", "raw", {"other": 1})) == "raw"


def test_source_keys_number_repeats_and_use_the_read_type_for_other() -> None:
    docs = [
        Document(id=uuid.uuid4(), document_type_code="CI"),
        Document(id=uuid.uuid4(), document_type_code="COA"),
        Document(id=uuid.uuid4(), document_type_code="COA"),
        Document(id=uuid.uuid4(), document_type_code="OTHER"),
        Document(id=uuid.uuid4(), document_type_code="OTHER"),
    ]
    keys = source_keys(docs, {docs[3].id: "BL_DRAFT"})
    assert list(keys.values()) == ["CI", "COA", "COA#2", "BL_DRAFT"]
    assert docs[4].id not in keys


def test_master_and_booking_sources() -> None:
    booking_id = uuid.uuid4()
    shipment = Shipment(
        consignee_text="Rhein GmbH", notify_text=None, pol="INNSA", pod="DEHAM", incoterm="FOB",
        value_currency="EUR",
    )  # fmt: skip
    lines = [
        ShipmentLine(hs_code="29141100", gross_weight=Decimal("1.5"), net_weight=Decimal("1"),
                     weight_unit="TNE", packages_count=10),
        ShipmentLine(hs_code="29153100", gross_weight=Decimal("500"), net_weight=Decimal("400"),
                     weight_unit="KGM", packages_count=5),
    ]  # fmt: skip
    containers = [
        Container(container_number="MSCU1234566", seal_numbers=["S1"], size_type="22G1",
                  booking_id=booking_id),
        Container(container_number=None, seal_numbers=[], size_type="22G1", booking_id=booking_id),
    ]  # fmt: skip
    booking = Booking(
        id=booking_id, booking_number="BKG1", vessel_name="SYN AURORA", voyage_no="1E",
        etd=datetime(2026, 12, 10, tzinfo=UTC), eta=None,
    )  # fmt: skip
    b = MatrixBuilder()
    dg = ProductDGInfo(un_number="1090", imdg_class="3")
    add_master(b, shipment, lines, containers, shipper_name="Acme", dg=dg)
    add_booking(b, booking, containers)
    add_booking(b, None, containers)  # no booking: nothing added
    m = b.fields
    assert m["goods.gross_weight_kg"]["MASTER"]["value"] == "2000"
    assert m["goods.net_weight_kg"]["MASTER"]["value"] == "1400"
    assert m["goods.packages_count"]["MASTER"]["value"] == 15
    assert m["goods.hs_code"]["MASTER"]["value"] == "29141100"
    assert m["container.numbers"]["MASTER"]["value"] == ["MSCU1234566"]
    assert m["dg.un_number"]["MASTER"]["value"] == "1090"
    assert "notify.text" not in m
    assert m["container.equipment"]["BOOKING"]["value"] == {"22G1": 2}
    assert m["transport.etd"]["BOOKING"]["value"] == "2026-12-10"
    assert "transport.eta" not in m


def test_unknown_weight_units_leave_the_total_out() -> None:
    b = MatrixBuilder()
    shipment = Shipment(pol=None, pod=None, incoterm="FOB")
    add_master(
        b, shipment,
        [ShipmentLine(hs_code=None, gross_weight=Decimal(1), net_weight=None, weight_unit="XYZ",
                      packages_count=None)],
        [],
    )  # fmt: skip
    assert "goods.gross_weight_kg" not in b.fields
    assert "goods.packages_count" not in b.fields


def test_document_rows_roll_up_into_lists_and_equipment() -> None:
    doc = Document(id=uuid.uuid4(), document_type_code="BL_DRAFT")
    b = MatrixBuilder()
    add_document(
        b,
        "BL_DRAFT",
        doc,
        [
            field("consignee.text", "Rhein GmbH", "RHEIN GMBH"),
            field("equipment.container_number", "MSCU 123456 6", "MSCU1234566", row=0),
            field("equipment.container_number", "TGHU1234565", "TGHU1234565", row=1),
            field("equipment.seal_number", "S1", "S1", row=0),
            field("equipment.type", "22g1", "22G1", row=0),
            field("equipment.type", "22G1", "22G1", row=1),
        ],
    )
    m = b.fields
    assert m["container.numbers"]["BL_DRAFT"]["value"] == ["MSCU1234566", "TGHU1234565"]
    assert m["container.seals"]["BL_DRAFT"]["value"] == ["S1"]
    assert m["container.equipment"]["BL_DRAFT"]["value"] == {"22G1": 2}
    assert m["consignee.text"]["BL_DRAFT"]["document_id"] == doc.id
    assert b.documents == ["BL_DRAFT"]
    assert b.document_ids == {"BL_DRAFT": doc.id}


def test_a_printed_container_list_wins_over_rows() -> None:
    doc = Document(id=uuid.uuid4(), document_type_code="PL")
    b = MatrixBuilder()
    add_document(
        b, "PL", doc,
        [field("container.numbers", "A", ["MSCU1234566"]),
         field("equipment.container_number", "X", "TGHU1234565", row=0)],
    )  # fmt: skip
    assert b.fields["container.numbers"]["PL"]["value"] == ["MSCU1234566"]


def test_pick_contact_prefers_primary_with_email_then_whatsapp() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    a = Contact(id=uuid.uuid4(), is_primary=False, email="a@x.test", whatsapp=None, created_at=now)
    b = Contact(id=uuid.uuid4(), is_primary=True, email="b@x.test", whatsapp=None, created_at=now)
    w = Contact(id=uuid.uuid4(), is_primary=True, email=None, whatsapp="+100", created_at=now)
    gone = Contact(
        id=uuid.uuid4(), is_primary=True, email="g@x.test", created_at=now, archived_at=now
    )
    assert pick_contact([a, b])[0] == b.id  # type: ignore[index]
    assert pick_contact([w, gone]) == (w.id, pick_contact([w])[1])  # type: ignore[index]
    assert pick_contact([w])[1].value == "whatsapp"  # type: ignore[index]
    assert pick_contact([gone]) is None
    assert pick_contact([]) is None
