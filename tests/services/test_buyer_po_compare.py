"""The buyer-PO comparison rules (ADR 0136): every rule, its severity, line matching, unit
conversion, the PO's own arithmetic and stable fingerprints."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.core.sell_constants import BaselineKind, DifferenceCode, DifferenceSeverity
from app.services.buyer_po_compare import (
    Baseline,
    Difference,
    Line,
    PlannedDocument,
    PurchaseOrderIn,
    Terms,
    compare,
    document_code,
    normalize_text,
)

C = DifferenceCode
S = DifferenceSeverity
ACETONE, TOLUENE = uuid.uuid4(), uuid.uuid4()

TERMS = Terms(
    currency="USD",
    incoterm="CIF",
    incoterm_place="Hamburg",
    payment_terms="30% advance, 70% against BL copy",
    payment_method="advance",
    latest_ship_date=date(2027, 1, 31),
    partial_shipment_allowed=True,
    transhipment_allowed=True,
)
QUOTED = (
    Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.2500"), ACETONE, "ACE-1"),
    Line(2, "Toluene", Decimal("8000"), "KGM", Decimal("0.9000"), TOLUENE, "TOL-1"),
)
BASELINE = Baseline(
    kind=BaselineKind.QUOTATION,
    ref="QT-26-001",
    terms=TERMS,
    lines=QUOTED,
    valid_until=date(2026, 12, 31),
    planned_documents=(
        PlannedDocument("CI", "Commercial invoice"),
        PlannedDocument("PL", "Packing list"),
        PlannedDocument("BL", "Bill of lading"),
        PlannedDocument("COO", "Certificate of origin"),
    ),
)
SAME = PurchaseOrderIn(
    terms=TERMS,
    lines=(
        Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.25"), ACETONE),
        Line(2, "Toluene", Decimal("8000"), "KGM", Decimal("0.9"), TOLUENE),
    ),
    po_date=date(2026, 12, 2),
    total_amount=Decimal("27200.00"),
    documents_required=("Commercial invoice in triplicate", "Packing list", "Full set of B/L"),
)


def codes(diffs: list[Difference]) -> list[tuple[DifferenceCode, DifferenceSeverity]]:
    return [(d.code, d.severity) for d in diffs]


def po(**kw: object) -> PurchaseOrderIn:
    return replace(SAME, **kw)  # type: ignore[arg-type]


def test_a_po_that_matches_the_quotation_has_no_differences() -> None:
    assert compare(BASELINE, SAME, minor_units=2) == []


@pytest.mark.parametrize(
    ("terms", "expected"),
    [
        (replace(TERMS, currency="EUR"), [(C.CURRENCY, S.BLOCKING)]),
        (replace(TERMS, incoterm="FOB"), [(C.INCOTERM, S.BLOCKING)]),
        (replace(TERMS, payment_method="open_account"), [(C.PAYMENT_METHOD, S.BLOCKING)]),
        (replace(TERMS, incoterm_place="Rotterdam"), [(C.INCOTERM_PLACE, S.WARNING)]),
        (replace(TERMS, incoterm_place="  HAMBURG. "), []),
        (replace(TERMS, payment_terms="100% advance"), [(C.PAYMENT_TERMS, S.WARNING)]),
        (
            replace(TERMS, payment_terms="30% Advance; 70% against B/L copy"),
            [(C.PAYMENT_TERMS, S.WARNING)],
        ),
        (
            replace(TERMS, payment_terms="30 % advance , 70% against BL copy"),
            [],
        ),
        (replace(TERMS, payment_terms="30% ADVANCE, 70% AGAINST BL COPY."), []),
        (replace(TERMS, latest_ship_date=date(2027, 1, 15)), [(C.LATEST_SHIP_DATE, S.WARNING)]),
        (replace(TERMS, latest_ship_date=date(2027, 2, 15)), []),
        (replace(TERMS, partial_shipment_allowed=False), [(C.PARTIAL_SHIPMENT, S.WARNING)]),
        (replace(TERMS, transhipment_allowed=False), [(C.TRANSHIPMENT, S.WARNING)]),
        (replace(TERMS, currency=None, incoterm=None, payment_terms=None), []),
        (replace(TERMS, currency="usd"), []),
    ],
)
def test_header_rules(
    terms: Terms, expected: list[tuple[DifferenceCode, DifferenceSeverity]]
) -> None:
    assert codes(compare(BASELINE, po(terms=terms), minor_units=2)) == expected


def test_a_ship_date_on_an_order_without_one_is_information() -> None:
    baseline = replace(BASELINE, terms=replace(TERMS, latest_ship_date=None))
    diffs = compare(baseline, SAME, minor_units=2)
    assert codes(diffs) == [(C.LATEST_SHIP_DATE, S.INFO)]
    assert diffs[0].ordered == "2027-01-31"


def test_a_po_that_allows_more_than_the_order_is_fine() -> None:
    baseline = replace(
        BASELINE, terms=replace(TERMS, partial_shipment_allowed=False, transhipment_allowed=None)
    )
    assert compare(baseline, SAME, minor_units=2) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.2400"), ACETONE),
            [(C.LINE_PRICE_LOWER, S.BLOCKING), (C.TOTAL, S.WARNING)],
        ),
        (
            Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.2600"), ACETONE),
            [(C.LINE_PRICE_HIGHER, S.INFO), (C.TOTAL, S.WARNING)],
        ),
        (
            Line(1, "Acetone 99.5%", Decimal("12000"), "KGM", Decimal("1.25"), ACETONE),
            [(C.LINE_QUANTITY, S.WARNING), (C.TOTAL, S.WARNING)],
        ),
        # 16 tonnes at 1250 per tonne is the same order.
        (
            Line(1, "Acetone 99.5%", Decimal("16"), "TNE", Decimal("1250"), ACETONE),
            [(C.LINE_UNIT, S.INFO)],
        ),
        (
            Line(1, "Acetone 99.5%", Decimal("16"), "TNE", Decimal("1240"), ACETONE),
            [(C.LINE_UNIT, S.INFO), (C.LINE_PRICE_LOWER, S.BLOCKING), (C.TOTAL, S.WARNING)],
        ),
        (
            Line(1, "Acetone 99.5%", Decimal("80"), "C62", Decimal("250"), ACETONE),
            [(C.LINE_UNIT, S.BLOCKING)],
        ),
    ],
)
def test_line_rules(line: Line, expected: list[tuple[DifferenceCode, DifferenceSeverity]]) -> None:
    diffs = compare(BASELINE, po(lines=(line, SAME.lines[1])), minor_units=2)
    assert codes(diffs) == expected


def test_price_differences_are_exact_to_four_decimals() -> None:
    near = Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.24999"), ACETONE)
    assert (
        compare(BASELINE, po(lines=(near, SAME.lines[1]), total_amount=None), minor_units=2) == []
    )
    lower = Line(1, "Acetone 99.5%", Decimal("16000"), "KGM", Decimal("1.2499"), ACETONE)
    diffs = compare(BASELINE, po(lines=(lower, SAME.lines[1]), total_amount=None), minor_units=2)
    assert codes(diffs) == [(C.LINE_PRICE_LOWER, S.BLOCKING)]
    assert (diffs[0].quoted, diffs[0].ordered) == ("1.25/KGM", "1.2499/KGM")


def test_lines_not_quoted_and_not_ordered() -> None:
    other = Line(3, "Xylene", Decimal("100"), "KGM", Decimal("2"), uuid.uuid4())
    diffs = compare(BASELINE, po(lines=(SAME.lines[0], other), total_amount=None), minor_units=2)
    assert codes(diffs) == [(C.LINE_NOT_QUOTED, S.BLOCKING), (C.LINE_NOT_ORDERED, S.WARNING)]
    assert diffs[0].line_no == 3
    assert diffs[1].field == "quoted_lines.2"


@pytest.mark.parametrize(
    "line",
    [
        # Matched by the buyer's item code equal to our SKU, by description, by a person's mapping.
        Line(1, "Solvent A", Decimal("16000"), "KGM", Decimal("1.25"), code="ace-1"),
        Line(1, "ACETONE 99.5 %", Decimal("16000"), "KGM", Decimal("1.25")),
        Line(1, "Their name", Decimal("16000"), "KGM", Decimal("1.25"), quotation_line_no=1),
    ],
)
def test_lines_are_matched_without_a_product(line: Line) -> None:
    diffs = compare(BASELINE, po(lines=(line, SAME.lines[1])), minor_units=2)
    assert diffs == []


def test_an_unidentified_line_is_matched_by_position_and_said_so() -> None:
    line = Line(1, "Item 1", Decimal("16000"), "KGM", Decimal("1.25"))
    diffs = compare(BASELINE, po(lines=(line, SAME.lines[1])), minor_units=2)
    assert codes(diffs) == [(C.LINE_MATCHED_BY_POSITION, S.INFO)]


def test_an_unknown_item_code_is_not_matched_by_position() -> None:
    line = Line(1, "Item 1", Decimal("16000"), "KGM", Decimal("1.25"), code="XYZ")
    diffs = compare(BASELINE, po(lines=(line, SAME.lines[1]), total_amount=None), minor_units=2)
    assert codes(diffs) == [(C.LINE_NOT_QUOTED, S.BLOCKING), (C.LINE_NOT_ORDERED, S.WARNING)]


def test_a_mapped_line_with_another_product_is_blocking() -> None:
    line = Line(
        1, "Toluene", Decimal("16000"), "KGM", Decimal("1.25"), TOLUENE, quotation_line_no=1
    )
    diffs = compare(BASELINE, po(lines=(line,), total_amount=None), minor_units=2)
    assert codes(diffs) == [(C.LINE_PRODUCT, S.BLOCKING), (C.LINE_NOT_ORDERED, S.WARNING)]


@pytest.mark.parametrize(
    ("amount", "total", "expected"),
    [
        (Decimal("20000.00"), Decimal("27200.00"), []),
        (Decimal("20000.01"), None, [(C.LINE_AMOUNT, S.WARNING)]),
        (None, Decimal("27200.01"), [(C.TOTAL, S.WARNING)]),
        (None, Decimal("27200"), []),
    ],
)
def test_the_pos_own_arithmetic(
    amount: Decimal | None,
    total: Decimal | None,
    expected: list[tuple[DifferenceCode, DifferenceSeverity]],
) -> None:
    first = replace(SAME.lines[0], amount=amount)
    diffs = compare(BASELINE, po(lines=(first, SAME.lines[1]), total_amount=total), minor_units=2)
    assert codes(diffs) == expected


def test_line_amounts_round_once_to_the_currency() -> None:
    # 3 x 0.3333 = 0.9999 -> 1.00 in USD, 0.9999 -> 1 in JPY, 0.9999 in a 4-digit currency.
    baseline = replace(
        BASELINE, lines=(Line(1, "Acetone", Decimal("3"), "KGM", Decimal("0.3333"), ACETONE),)
    )
    line = Line(
        1, "Acetone", Decimal("3"), "KGM", Decimal("0.3333"), ACETONE, amount=Decimal("1.00")
    )
    assert compare(baseline, po(lines=(line,), total_amount=None), minor_units=2) == []
    assert codes(compare(baseline, po(lines=(line,), total_amount=None), minor_units=4)) == [
        (C.LINE_AMOUNT, S.WARNING)
    ]


@pytest.mark.parametrize(
    ("documents", "expected"),
    [
        (("Certificate of origin issued by chamber of commerce",), []),
        (("Phytosanitary certificate",), [(C.DOCUMENT_NOT_PLANNED, S.WARNING)]),
        (
            ("Certificate of analysis", "certificate of analysis"),
            [(C.DOCUMENT_NOT_PLANNED, S.WARNING)],
        ),
        (("Halal certificate",), [(C.DOCUMENT_NOT_PLANNED, S.WARNING)]),
        (("Letter of indemnity",), [(C.DOCUMENT_UNKNOWN, S.WARNING)]),
        (("Sea waybill",), []),
        (("", "  "), []),
    ],
)
def test_documents_required(
    documents: tuple[str, ...], expected: list[tuple[DifferenceCode, DifferenceSeverity]]
) -> None:
    assert codes(compare(BASELINE, po(documents_required=documents), minor_units=2)) == expected


def test_a_document_named_like_a_planned_one_is_known() -> None:
    baseline = replace(
        BASELINE, planned_documents=(PlannedDocument("OTHER", "Letter of indemnity"),)
    )
    assert compare(baseline, po(documents_required=("Letter of Indemnity",)), minor_units=2) == []


def test_marking_and_an_expired_quotation() -> None:
    diffs = compare(
        BASELINE, po(marking=" Mark: RC/HAM/001 ", po_date=date(2027, 1, 5)), minor_units=2
    )
    assert codes(diffs) == [(C.MARKING, S.INFO), (C.QUOTATION_EXPIRED, S.WARNING)]
    assert diffs[0].ordered == "Mark: RC/HAM/001"
    # An order typed in without a quotation has no validity to expire.
    order = replace(BASELINE, kind=BaselineKind.SALES_ORDER)
    assert codes(compare(order, po(po_date=date(2027, 1, 5)), minor_units=2)) == []


def test_fingerprints_follow_the_values() -> None:
    a = compare(BASELINE, po(terms=replace(TERMS, currency="EUR")), minor_units=2)[0]
    b = compare(BASELINE, po(terms=replace(TERMS, currency="EUR")), minor_units=2)[0]
    c = compare(BASELINE, po(terms=replace(TERMS, currency="GBP")), minor_units=2)[0]
    assert a.fingerprint == b.fingerprint != c.fingerprint
    assert len(a.fingerprint) == 64


def test_messages_are_short_and_never_say_agent() -> None:
    worst = po(
        terms=Terms(currency="EUR", incoterm="FOB", incoterm_place="x" * 300),
        lines=(Line(1, "y" * 900, Decimal("1"), "C62", Decimal("1"), uuid.uuid4()),),
        documents_required=("z" * 200,),
        marking="m",
    )
    for d in compare(BASELINE, worst, minor_units=2):
        assert len(d.message) <= 500
        assert "agent" not in d.message.lower()


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("3 originals of commercial invoice", "CI"),
        ("Packing list", "PL"),
        ("Full set clean on board bills of lading", "BL"),
        ("Safety data sheet", "MSDS"),
        ("GSP Form A certificate of origin", "COO_PREF"),
        ("Letter of indemnity", None),
    ],
)
def test_document_codes(text: str, code: str | None) -> None:
    assert document_code(text) == code


def test_normalize_text() -> None:
    assert normalize_text("  Café,  HAMBURG. ") == "cafe hamburg"
    assert normalize_text(None) == ""
