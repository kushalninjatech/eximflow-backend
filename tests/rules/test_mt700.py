"""SWIFT MT700 / MT707 parsing on synthetic messages."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.rules_constants import LCConditionKind, ShipmentTerm
from app.rules.lc.mt700 import (
    MT700ParseError,
    MT707ParseError,
    document_type_of,
    parse_condition_clause,
    parse_document_clause,
    parse_mt700,
    parse_mt707,
    shipment_term,
    split_clauses,
    split_tags,
    swift_amount,
    swift_date,
)
from tests.rules.samples import MT700_FULL, MT700_MINIMAL, MT707_EXTEND


def test_full_message_typed_fields() -> None:
    lc = parse_mt700(MT700_FULL)
    assert lc.lc_number == "LC-SYN-2026-0042"
    assert (lc.sequence, lc.form, lc.applicable_rules) == (
        "1/1",
        "IRREVOCABLE",
        "UCP LATEST VERSION",
    )
    assert lc.issue_date == date(2026, 11, 1)
    assert (lc.expiry_date, lc.expiry_place) == (date(2027, 1, 15), "HAMBURG")
    assert (lc.currency, lc.amount) == ("USD", Decimal("125000.50"))
    assert isinstance(lc.amount, Decimal)
    assert (lc.tolerance_plus_pct, lc.tolerance_minus_pct) == (Decimal(10), Decimal(10))
    assert lc.available_with_by == "ANY BANK\nBY NEGOTIATION"
    assert (lc.draft_terms, lc.drawee) == ("AT SIGHT", "SYNTHDEHHXXX")
    assert lc.partial_shipments is ShipmentTerm.NOT_ALLOWED
    assert lc.transhipment is ShipmentTerm.ALLOWED
    assert (lc.port_of_loading, lc.port_of_discharge) == ("NHAVA SHEVA, INDIA", "HAMBURG, GERMANY")
    assert lc.latest_shipment_date == date(2026, 12, 15)
    assert lc.goods_description is not None
    assert "ACETONE" in lc.goods_description
    assert lc.applicant is not None
    assert lc.applicant.startswith("RHEINWERK SYNTHETIK GMBH")
    assert lc.beneficiary is not None
    assert "MERIDIAN SYNTHETIC EXPORTS" in lc.beneficiary
    assert lc.issuing_bank == "SYNTHDEHHXXX"
    assert (lc.presentation_days, lc.confirmation) == (21, "CONFIRM")
    assert lc.charges is not None
    assert lc.instructions is not None
    assert lc.warnings == []
    assert set(lc.tags) >= {"20", "31D", "32B", "45A", "46A", "47A", "71D", "48", "49"}


def test_46a_documents_are_split_and_structured() -> None:
    docs = parse_mt700(MT700_FULL).documents
    assert [d.document_type_code for d in docs] == ["CI", "PL", "BL", "COO", "INS", "INSP", "BC"]
    ci, pl, bl, coo, ins, insp, bc = docs
    assert (ci.originals, ci.copies) == (3, 2)
    assert (pl.originals, pl.copies) == (1, 2)  # "in triplicate"
    assert bl.full_set
    assert bl.originals == 3
    assert bl.required_fields == {
        "consignee": "TO ORDER OF SYNTHETIC BANK AG",
        "notify": "APPLICANT",
        "freight": "PREPAID",
        "clean_on_board": True,
    }
    assert (coo.issuer, coo.originals) == ("CHAMBER OF COMMERCE", 1)
    assert ins.required_fields["coverage_pct"] == 110
    assert ins.required_fields["cargo_clauses"] == "A"
    assert ins.required_fields["endorsement"] == "blank"
    assert insp.is_risky
    assert insp.issuer == "APPLICANT"
    assert not bc.is_risky
    assert [d.position for d in docs] == list(range(1, 8))


def test_47a_conditions_are_classified() -> None:
    conditions = parse_mt700(MT700_FULL).conditions
    assert [c.kind for c in conditions] == [
        LCConditionKind.MUST_SHOW_FIELD,
        LCConditionKind.DISCREPANCY_FEE,
        LCConditionKind.THIRD_PARTY_DOCUMENTS,
        LCConditionKind.DOCS_BEFORE_ISSUE_DATE,
        LCConditionKind.VESSEL_AGE,
        LCConditionKind.NOT_ACCEPTABLE,
        LCConditionKind.LANGUAGE,
        LCConditionKind.OTHER,
    ]
    fee = conditions[1]
    assert fee.params == {"currency": "USD", "amount": "75.00"}
    assert conditions[2].params == {"acceptable": True}
    assert conditions[3].params == {"acceptable": False}
    assert conditions[4].is_risky
    assert conditions[4].params == {"max_years": 20}
    assert conditions[5].applies_to == ["BL"]
    assert conditions[0].applies_to == ["ALL"]


def test_minimal_message_and_defaults() -> None:
    lc = parse_mt700(MT700_MINIMAL)
    assert (lc.lc_number, lc.amount, lc.currency) == ("SYN/LC/7", Decimal("1000"), "EUR")
    assert lc.expiry_place == "SEOUL"
    assert lc.presentation_days == 21
    assert (lc.documents, lc.conditions) == ([], [])
    assert lc.tolerance_plus_pct == 0


def test_terms_for_checks() -> None:
    terms = parse_mt700(MT700_FULL).terms()
    assert terms.maximum_amount == Decimal("137500.550")
    assert terms.latest_shipment_date == date(2026, 12, 15)
    assert terms.partial_shipments is ShipmentTerm.NOT_ALLOWED


def test_crlf_and_no_envelope() -> None:
    text = ":20:ABC\r\n:31D:270101PARIS\r\n:32B:EUR10,5\r\n:45A:LINE ONE\r\nLINE TWO\r\n"
    lc = parse_mt700(text)
    assert lc.goods_description == "LINE ONE\nLINE TWO"
    assert lc.amount == Decimal("10.5")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("hello", "no SWIFT tags"),
        (":31D:270101X\n:32B:USD1,", ":20:"),
        (":20:A\n:32B:USD1,", ":31D:"),
        (":20:A\n:31D:27013XPARIS\n:32B:USD1,", ":31D:"),
        (":20:A\n:31D:270101\n", ":32B:"),
        (":20:A\n:31D:270101\n:32B:USD1.000,00", ":32B:"),
        (":20:A\n:31D:270101\n:32B:1000,00", ":32B:"),
        (":20:\n:31D:270101\n:32B:USD1,", ":20:"),
        ("x" * 100_001, "too long"),
    ],
)
def test_unreadable_messages(text: str, message: str) -> None:
    with pytest.raises(MT700ParseError, match=message):
        parse_mt700(text)


def test_warnings_for_odd_but_readable_fields() -> None:
    text = "\n".join(
        [
            ":20:A",
            ":20:B",
            ":31C:991399",
            ":31D:270101",
            ":32B:USD1,",
            ":39A:ABOUT 10 PCT",
            ":43P:SOMETIMES",
            ":43T:PROHIBITED",
            ":44C:2701XX",
            ":44D:JANUARY 2027",
            ":48:WITHIN 15 DAYS AFTER SHIPMENT",
        ]
    )
    lc = parse_mt700(text)
    assert lc.lc_number == "A"
    assert lc.transhipment is ShipmentTerm.NOT_ALLOWED
    assert lc.presentation_days == 15
    assert lc.tolerance_plus_pct == 0
    assert len(lc.warnings) == 6


def test_split_tags_ignores_envelope_trailer() -> None:
    tags, warnings = split_tags("{1:X}{4:\n:20:A\n:31D:270101\n-}{5:{CHK:1}}")
    assert tags == {"20": "A", "31D": "270101"}
    assert warnings == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("261231", date(2026, 12, 31)),
        ("270229", None),
        ("2612", None),
        ("261231LONDON", date(2026, 12, 31)),
    ],
)
def test_swift_date(raw: str, expected: date | None) -> None:
    assert swift_date(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("125000,50", Decimal("125000.50")),
        ("1000,", Decimal(1000)),
        ("12.5", Decimal("12.5")),
        ("1,2,3", None),
        ("x", None),
        ("-5,", None),
    ],
)
def test_swift_amount(raw: str, expected: Decimal | None) -> None:
    assert swift_amount(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ALLOWED", ShipmentTerm.ALLOWED),
        ("NOT ALLOWED", ShipmentTerm.NOT_ALLOWED),
        ("PROHIBITED", ShipmentTerm.NOT_ALLOWED),
        ("conditional", ShipmentTerm.CONDITIONAL),
        ("MAYBE", None),
        (None, None),
    ],
)
def test_shipment_term(raw: str | None, expected: ShipmentTerm | None) -> None:
    assert shipment_term(raw) == expected


def test_split_clauses_styles() -> None:
    assert split_clauses("1. INVOICE\n2) PACKING LIST\n  IN 3 COPIES\n(3) B/L") == [
        "INVOICE",
        "PACKING LIST IN 3 COPIES",
        "B/L",
    ]
    assert split_clauses("ONE CLAUSE ONLY\nCONTINUED") == ["ONE CLAUSE ONLY CONTINUED"]
    assert split_clauses(None) == []
    assert split_clauses("- A\n* B\n\n+ C") == ["A", "B", "C"]


@pytest.mark.parametrize(
    ("clause", "code"),
    [
        ("SIGNED COMMERCIAL INVOICE IN 4 COPIES", "CI"),
        ("DETAILED PACKING LIST", "PL"),
        ("2/3 ORIGINAL CLEAN ON BOARD B/L", "BL"),
        ("AIR WAYBILL CONSIGNED TO APPLICANT", "AWB"),
        ("GSP CERTIFICATE OF ORIGIN FORM A", "COO_PREF"),
        ("CERTIFICATE OF ORIGIN UNDER AIFTA", "COO_PREF"),
        ("CERTIFICATE OF ORIGIN SHOWING INVOICE NUMBER", "COO"),
        ("INSURANCE CERTIFICATE FOR 110 PCT", "INS"),
        ("PHYTOSANITARY CERTIFICATE", "PHYTO"),
        ("HEALTH CERTIFICATE ISSUED BY EIC", "HEALTH"),
        ("FUMIGATION CERTIFICATE", "FUMIG"),
        ("CERTIFICATE OF ANALYSIS FROM MANUFACTURER", "COA"),
        ("DANGEROUS GOODS DECLARATION", "DGD"),
        ("MATERIAL SAFETY DATA SHEET", "SDS"),
        ("HALAL CERTIFICATE", "HALAL"),
        ("COPY OF SHIPMENT ADVICE SENT TO APPLICANT", "SHIPPING_ADVICE"),
        ("BENEFICIARY'S CERTIFICATE THAT CERTIFICATE OF ORIGIN WAS SENT", "BC"),
        ("DRAFTS AT 90 DAYS SIGHT", "DRAFT"),
        ("WEIGHT LIST", "OTHER"),
    ],
)
def test_document_type_of(clause: str, code: str) -> None:
    assert document_type_of(clause) == code


@pytest.mark.parametrize(
    ("clause", "originals", "copies", "full_set"),
    [
        ("INVOICE IN 3 (THREE) ORIGINALS AND 2 COPIES", 3, 2, False),
        ("INVOICE ONE ORIGINAL AND TWO COPIES", 1, 2, False),
        ("PACKING LIST IN DUPLICATE", 1, 1, False),
        ("PACKING LIST IN QUADRUPLICATE", 1, 3, False),
        ("FULL SET OF B/L", None, None, True),
        ("3/3 SIGNED ORIGINAL BILLS OF LADING", 3, None, True),
        ("2/3 ORIGINAL B/L", 2, None, False),
        ("CERTIFICATE OF ORIGIN", None, None, False),
    ],
)
def test_originals_and_copies(
    clause: str, originals: int | None, copies: int | None, full_set: bool
) -> None:
    doc = parse_document_clause(1, clause)
    assert (doc.originals, doc.copies, doc.full_set) == (originals, copies, full_set)


def test_bl_to_order_without_bank_and_soft_clauses() -> None:
    doc = parse_document_clause(1, "B/L MADE OUT TO ORDER AND BLANK ENDORSED, NOTIFY: ACME LTD")
    assert doc.required_fields["consignee"] == "TO ORDER"
    assert doc.required_fields["notify"] == "ACME LTD"
    assert parse_document_clause(2, "QUALITY CERTIFICATE COUNTERSIGNED BY APPLICANT").is_risky


@pytest.mark.parametrize(
    ("clause", "kind", "params"),
    [
        (
            "DOCUMENTS MUST QUOTE OUR CREDIT NUMBER",
            LCConditionKind.MUST_SHOW_FIELD,
            {"field": "lc.number"},
        ),
        (
            "EUR 50 WILL BE CHARGED FOR DISCREPANCIES",
            LCConditionKind.DISCREPANCY_FEE,
            {"currency": "EUR", "amount": "50"},
        ),
        (
            "THIRD PARTY DOCUMENTS ARE NOT ACCEPTABLE",
            LCConditionKind.THIRD_PARTY_DOCUMENTS,
            {"acceptable": False},
        ),
        (
            "+/- 5 PCT MORE OR LESS IN QUANTITY ACCEPTABLE",
            LCConditionKind.QUANTITY_TOLERANCE,
            {"pct": 5},
        ),
        (
            "DOCUMENTS IN THE ENGLISH LANGUAGE ONLY",
            LCConditionKind.LANGUAGE,
            {"language": "ENGLISH"},
        ),
        ("SHORT FORM B/L NOT ACCEPTABLE", LCConditionKind.NOT_ACCEPTABLE, {"what": "SHORT FORM"}),
        (
            "INSPECTION CERTIFICATE SIGNED BY APPLICANT REQUIRED",
            LCConditionKind.APPLICANT_CONTROLLED,
            {},
        ),
        ("GOODS TO BE SHIPPED IN NEW BAGS", LCConditionKind.OTHER, {}),
    ],
)
def test_condition_kinds(clause: str, kind: LCConditionKind, params: dict[str, object]) -> None:
    c = parse_condition_clause(1, clause)
    assert (c.kind, c.params) == (kind, params)
    assert c.is_risky is (kind is LCConditionKind.APPLICANT_CONTROLLED)


def test_condition_applies_to_named_documents() -> None:
    c = parse_condition_clause(1, "INVOICE AND PACKING LIST MUST SHOW THE CREDIT NUMBER")
    assert c.applies_to == ["CI", "PL"]


# ---------------------------------------------------------------- MT707


def test_mt707_updates() -> None:
    a = parse_mt707(MT707_EXTEND)
    assert (a.number, a.date_of_amendment) == (1, date(2026, 11, 20))
    assert a.amount_increase == Decimal("5000.00")
    assert a.amount_decrease is None
    assert a.updates["expiry_date"] == date(2027, 2, 15)
    assert a.updates["latest_shipment_date"] == date(2027, 1, 10)
    assert a.updates["transhipment"] == ShipmentTerm.NOT_ALLOWED
    assert a.updates["presentation_days"] == 15
    assert (a.updates["tolerance_plus_pct"], a.updates["tolerance_minus_pct"]) == (
        Decimal(5),
        Decimal(5),
    )
    assert a.unsupported == ["46B"]


def test_mt707_replace_all_text_and_decrease() -> None:
    a = parse_mt707(
        ":20:X\n:33B:USD100,\n:31D:270301PARIS\n:45B:/REPALL/NEW GOODS TEXT\n:44E:MUNDRA\n:99Z:?"
    )
    assert a.amount_decrease == Decimal(100)
    assert a.updates["goods_description"] == "NEW GOODS TEXT"
    assert a.updates["expiry_place"] == "PARIS"
    assert a.updates["port_of_loading"] == "MUNDRA"
    assert a.unsupported == ["99Z"]
    assert a.number is None


@pytest.mark.parametrize(
    "text",
    [":31E:2701XX", ":32B:USD1.0,0", ":39A:TEN", ":44C:XX", ":43P:SOMETIMES"],
)
def test_mt707_bad_fields(text: str) -> None:
    with pytest.raises(MT707ParseError):
        parse_mt707(text)
