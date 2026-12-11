"""The filed shipping bill's fields mapped to a declaration (#648, ADR 0720): pure, no I/O."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.packs.customs import GENERIC_EXPORT
from app.packs.in_.customs import IGST_REFUND_MATCH_FIELDS, SHIPPING_BILL
from app.rules.declaration_proposal import (
    GstLine,
    MappedDeclaration,
    StoredField,
    gst_amount_differences,
    gst_invoice_number,
    gst_lines_of,
    igst_status,
    propose,
    refund_match_fields,
    unit_code,
)


def sf(
    key: str,
    text: str | None,
    normalized: Any = None,
    *,
    row: int | None = None,
    status: str = "needs_review",
    quote: str | None = None,
) -> StoredField:
    return StoredField(
        id=uuid.uuid4(),
        field_key=key,
        row_index=row,
        value_text=text,
        normalized=normalized,
        status=status,
        quote=quote,
        page=1 if quote else None,
    )


def money(amount: str) -> dict[str, Any]:
    return {"amount": amount, "currency": None}


def full_sb(basis: str = "On payment of IGST") -> list[StoredField]:
    """A synthetic shipping bill as Document reading stores it (normalised forms included)."""
    return [
        sf("customs.declaration_number", "48 21937", "4821937", quote="SB No. 48 21937"),
        sf("customs.declaration_date", "08/12/2026", "2026-12-08"),
        sf("customs.office", "innsa1", "INNSA1"),
        sf("invoice.currency", "USD", "USD"),
        sf("invoice.number", "SYN-2026-0471", "SYN-2026-0471"),
        sf("customs.value", "12,400.00", money("12400.0000")),
        sf("customs.exchange_rate", "83.45", "83.45"),
        sf("customs.value_local", "10,34,780.00", money("1034780.0000")),
        sf("shipper.customs_id", "aaacs 7421k", "AAACS7421K"),
        sf("shipper.tax_id", "24AAACS7421K1Z3", "24AAACS7421K1Z3", status="confirmed"),
        sf("shipper.bank_code", "0510005 1234560", "05100051234560"),
        sf("customs.export_tax_basis", basis, basis.upper()),
        sf("customs.export_tax_amount", "18,450.00", money("18450.0000")),
        # item 1: RoDTEP and drawback
        sf("line.description", "Black pepper whole", "BLACK PEPPER WHOLE", row=0),
        sf("line.hs_code", "0904.11.10", "09041110", row=0),
        sf("line.quantity", "950 KGS", {"value": "950", "unit_text": "KGS"}, row=0),
        sf("line.amount", "11,875.00", money("11875.0000"), row=0),
        sf("line.scheme_code", "60", "60", row=0),
        sf("line.duty_remission_amount", "1,000.00", money("1000.0000"), row=0),
        sf("line.drawback_amount", "880.00", money("880.0000"), row=0),
        sf("line.drawback_serial_no", "0904a", "0904A", row=0),
        # item 2: RoDTEP only, free scheme
        sf("line.description", "Pepper powder", "PEPPER POWDER", row=1),
        sf("line.hs_code", "09041200", "09041200", row=1),
        sf("line.quantity", "1 MTS", {"value": "1", "unit_text": "MTS"}, row=1),
        sf("line.amount", "525.00", money("525.0000"), row=1),
        sf("line.scheme_code", "00", "00", row=1),
        sf("line.duty_remission_amount", "50", money("50.0000"), row=1),
    ]


def paths(m: MappedDeclaration) -> set[str]:
    return {s.path for s in m.sources}


def test_full_in_sb() -> None:
    m = propose("IN", SHIPPING_BILL, full_sb())
    assert m.header == {
        "number": "4821937",
        "declaration_date": date(2026, 12, 8),
        "customs_office": "INNSA1",
        "value_basis": "FOB",
        "currency": "USD",
        "value": Decimal("12400.00"),
        "exchange_rate": Decimal("83.45"),
        "base_value": Decimal("1034780.00"),
    }
    assert m.data == {
        "iec": "AAACS7421K",
        "gstin": "24AAACS7421K1Z3",
        "ad_code": "05100051234560",
        "igst_status": "igst_paid",
        "igst_amount": "18450.00",
        "sb_type": "drawback",
    }
    first, second = m.lines
    assert (first.line_no, first.row_index, first.unit_text) == (1, 0, "KGS")
    assert first.values == {
        "description": "Black pepper whole",
        "tariff_code": "09041110",
        "quantity": Decimal("950"),
        "quantity_unit": "KGM",
        "value": Decimal("11875.00"),
    }
    assert first.data == {
        "scheme_code": "60",
        "rodtep_amount": "1000.00",
        "rodtep": True,
        "drawback_amount": "880.00",
        "drawback": True,
        "drawback_serial_no": "0904A",
    }
    assert second.values["quantity_unit"] == "TNE"
    assert second.data == {"scheme_code": "00", "rodtep_amount": "50.00", "rodtep": True}
    # One source per set path (the pack's constant value basis has none).
    set_paths = {k for k in m.header if k != "value_basis"} | {f"data.{k}" for k in m.data}
    for ln in m.lines:
        set_paths |= {f"lines.{ln.line_no}.{k}" for k in ln.values}
        set_paths |= {f"lines.{ln.line_no}.data.{k}" for k in ln.data}
    assert paths(m) == set_paths
    assert len(m.sources) == len(set_paths)
    number = next(s for s in m.sources if s.path == "number")
    assert (number.field_key, number.quote, number.page, number.status) == (
        "customs.declaration_number",
        "SB No. 48 21937",
        1,
        "needs_review",
    )
    gstin = next(s for s in m.sources if s.path == "data.gstin")
    assert gstin.status == "confirmed"
    sb_type = next(s for s in m.sources if s.path == "data.sb_type")
    assert sb_type.field_key == "line.drawback_amount"
    assert m.not_read == ("lines.2.data.drawback_amount", "lines.2.data.drawback_serial_no")
    # The SB's invoice and goods fields are kept for the comparison with the invoice.
    assert set(m.extra) == {"invoice.number"}


@pytest.mark.parametrize(
    ("basis", "status"),
    [
        ("LUT", "lut"),
        ("Export under LUT ARN AD240326000001", "lut"),
        ("Under Bond", "bond"),
        ("On payment of IGST", "igst_paid"),
        ("IGST PAID", "igst_paid"),
        ("Payment", "igst_paid"),
        ("Solution", None),
        ("", None),
    ],
)
def test_igst_basis_mapping(basis: str, status: str | None) -> None:
    assert igst_status(basis) == status
    if not basis:
        return
    m = propose("IN", SHIPPING_BILL, full_sb(basis))
    assert m.data.get("igst_status") == status
    # The IGST amount is taken only on payment of IGST.
    assert ("igst_amount" in m.data) is (status == "igst_paid")
    if status is None:
        assert "data.igst_status" in m.not_read


def test_not_read_paths() -> None:
    fields = [
        sf("customs.declaration_number", "4821937", "4821937"),
        sf("customs.value", "12,400.00", money("12400.0000")),
        sf("customs.export_tax_basis", "On payment of IGST", "ON PAYMENT OF IGST"),
        sf("line.description", "Black pepper whole", None, row=0),
        sf("line.quantity", "950 BAGS", {"value": "950", "unit_text": "BAGS"}, row=0),
    ]
    m = propose("IN", SHIPPING_BILL, fields)
    assert m.header == {"number": "4821937", "value": Decimal("12400.00"), "value_basis": "FOB"}
    assert set(m.not_read) >= {
        "declaration_date",
        "customs_office",
        "currency",
        "exchange_rate",
        "base_value",  # non-INR value with no local value
        "data.iec",
        "data.gstin",
        "data.ad_code",
        "data.igst_amount",
        "data.sb_type",
        "lines.1.tariff_code",
        "lines.1.quantity",  # BAGS has no unit code: both left unset
        "lines.1.quantity_unit",
        "lines.1.value",
        "lines.1.data.scheme_code",
    }
    assert "number" not in m.not_read
    assert "data.igst_status" not in m.not_read
    (line,) = m.lines
    assert line.values == {"description": "Black pepper whole"}
    assert line.unit_text == "BAGS"


def test_typed_text_without_normalised_form() -> None:
    """A field typed with no stored normalised form is normalised here the same way."""
    fields = [
        sf("customs.declaration_date", "2026-12-08"),
        sf("customs.value", "USD 12,400.00"),
        sf("line.description", "Black pepper whole", row=0),
        sf("line.quantity", "950 KGS", row=0),
    ]
    m = propose("IN", SHIPPING_BILL, fields)
    assert m.header["declaration_date"] == date(2026, 12, 8)
    assert m.header["value"] == Decimal("12400.00")
    assert m.lines[0].values["quantity"] == Decimal("950")
    assert m.lines[0].values["quantity_unit"] == "KGM"


def test_non_in_country_no_pack_data() -> None:
    m = propose("DE", GENERIC_EXPORT, full_sb())
    assert m.data == {}
    assert all(ln.data == {} for ln in m.lines)
    assert m.header["number"] == "4821937"
    assert m.header["value_basis"] == "FOB"
    assert not any(p.startswith("data.") or ".data." in p for p in paths(m))
    assert not any(p.startswith("data.") or ".data." in p for p in m.not_read)
    # The IN-only fields stay with the document's other fields.
    assert {"shipper.customs_id", "customs.export_tax_basis"} <= set(m.extra)
    assert refund_match_fields("DE", {"igst_status": "igst_paid"}) == frozenset()


def test_unit_codes_and_refund_fields() -> None:
    assert (unit_code("KGS"), unit_code("MTS"), unit_code("PCS")) == ("KGM", "TNE", "H87")
    assert unit_code("TONS") is None  # ambiguous
    assert unit_code("BAGS") is None
    assert "invoice.number" in IGST_REFUND_MATCH_FIELDS
    assert refund_match_fields("IN", {"igst_status": "igst_paid"}) == IGST_REFUND_MATCH_FIELDS
    assert refund_match_fields("IN", {"igst_status": "lut"}) == frozenset()


def _gst(number: str, taxable: str | None, tax: str | None, gstin: str = "A") -> GstLine:
    return GstLine(
        number,
        Decimal(taxable) if taxable is not None else None,
        Decimal(tax) if tax is not None else None,
        gstin,
    )


def test_gst_invoice_number_prefers_the_equal_line() -> None:
    lines = [_gst("EXP/1", "1", "1"), _gst("EXP/2", "1", "1")]
    assert gst_invoice_number("exp-2", lines) == "EXP/2"
    assert gst_invoice_number("CI-9", lines) == "EXP/1"  # a difference to show
    assert gst_invoice_number("CI-9", []) is None


def test_gst_lines_use_only_the_exporters_gstin_and_latest_upload() -> None:
    u1, u2, u3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    lines = [  # newest upload first
        GstLine("A2", Decimal(1), Decimal(1), "G1", u1),
        GstLine("A1", Decimal(1), Decimal(1), "G1", u2),  # an older upload of the same GSTIN
        GstLine("B", Decimal(1), Decimal(1), "G2", u3),
    ]
    assert [ln.invoice_number for ln in gst_lines_of(lines, "g2")] == ["B"]
    assert [ln.invoice_number for ln in gst_lines_of(lines, "G1")] == ["A2"]
    assert gst_lines_of(lines, "G3") == []  # never another registration's lines
    assert [ln.invoice_number for ln in gst_lines_of(lines, None)] == ["A2", "B"]  # pooled


def test_gst_amount_differences_use_the_tolerance() -> None:
    lines = [_gst("A", "1000.00", "180.00"), _gst("B", "500.00", "90.00")]
    assert gst_amount_differences(Decimal("270.50"), Decimal("1500"), lines) == []
    found = gst_amount_differences(Decimal("300"), Decimal("1400"), lines)
    assert [(d.kind, d.shipping_bill, d.gstr1) for d in found] == [
        ("igst_amount", Decimal("300"), Decimal("270.00")),
        ("taxable_value", Decimal("1400"), Decimal("1500.00")),
    ]
    assert gst_amount_differences(None, Decimal("1"), [_gst("A", None, None)]) == []
