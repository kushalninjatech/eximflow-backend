"""The checklist check's pure comparison (#647, ADR 0720): field rules, item lines paired by key,
and the rounds between versions. Synthetic values only."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import cast

import pytest

from app.rules.checks.model import FieldData
from app.rules.customs_checklist import (
    CORE_RULES,
    PACK_RULES,
    Finding,
    Line,
    Value,
    compare,
    pair_lines,
    round_statuses,
    rules_for,
    unit_code,
)

IN_RULES = rules_for("IN")

# key -> (checklist value that agrees, our value, checklist value that differs, severity)
CASES: dict[str, tuple[object, object, object, str]] = {
    "invoice.number": ("syn-2026/0417", "SYN-2026-0417", "SYN-2026-0418", "blocking"),
    "invoice.date": ("09 Dec 2026", "2026-12-09", "2026-12-08", "blocking"),
    "invoice.currency": ("usd", "USD", "EUR", "blocking"),
    "invoice.amount": (Decimal("20000.004"), Decimal("20000.00"), Decimal("20000.50"), "blocking"),
    "incoterm": ("fob", "FOB", "CIF", "blocking"),
    "buyer.name": (
        "Rhein Synthetic Chemie GmbH",
        "Rhein Synthetic Chemie & Co. GmbH",
        "Baltic Polymers",
        "check",
    ),
    "transport.pol": ("INNSA1", "INNSA", "INMUN1", "blocking"),
    "transport.pod": ("DEHAM", "DEHAM", "NLRTM", "check"),
    "goods.destination_country": ("Germany", "DE", "France", "blocking"),
    "goods.hs_code": ("0904.11.10", "09041110", "0904.12.00", "blocking"),
    "goods.packages_count": ("100", 100, "99", "blocking"),
    "goods.net_weight_kg": ("16050", Decimal("16000"), "16100", "blocking"),
    "goods.gross_weight_kg": ("17250", Decimal("17250.5"), "18000", "check"),
    "goods.marks": ("RSC/HAM/1-100", "RSC/HAM/1-100", "XYZ 55", "check"),
    "customs.exchange_rate": ("84.10", Decimal("84.1"), "84.15", "check"),
    "customs.value": (Decimal("20000.80"), Decimal("20000"), Decimal("20010"), "check"),
    "shipper.customs_id": ("0 3 0 4 0 0 1 2 3 4", "0304001234", "0304009999", "blocking"),
    "shipper.tax_id": (
        "24AAPFU0939F1ZV",
        ["27AAPFU0939F1ZV", "24AAPFU0939F1ZV"],
        "29AAPFU0939F1ZV",
        "blocking",
    ),
    "shipper.bank_code": ("0510005 1234560", ["05100051234560"], "0510005999999", "blocking"),
    "customs.export_tax_basis": ("Export under LUT", "LUT", "IGST paid", "check"),
    "customs.duty_remission_claimed": ("Y", True, "N", "blocking"),
    "customs.exporter_declaration": ("yes", True, "no", "check"),
}


def test_every_in_rule_has_a_case() -> None:
    assert {r.key for r in IN_RULES} == set(CASES)


def _one(key: str, ck: object | None, ours: object | None) -> list[Finding]:
    checklist = {key: Value(cast(FieldData, ck), field_id=uuid.uuid4())} if ck is not None else {}
    mine = {key: Value(cast(FieldData, ours), source="SRC")} if ours is not None else {}
    return compare(checklist, [], mine, [], IN_RULES)


@pytest.mark.parametrize("key", sorted(CASES))
def test_rule_table(key: str) -> None:
    agree, ours, differ, severity = CASES[key]
    [found] = _one(key, agree, ours)
    assert found.result == "match", (key, found)
    assert found.our_source == "SRC"
    [found] = _one(key, differ, ours)
    assert found.result == severity, (key, found)
    assert found.checklist_value is not None
    assert found.our_value is not None


def test_not_read_and_no_reference() -> None:
    [only_ours] = _one("transport.pol", None, "INNSA")
    assert (only_ours.result, only_ours.checklist_value, only_ours.our_value) == (
        "not_read",
        None,
        "INNSA",
    )
    [only_ck] = _one("customs.export_tax_basis", "LUT", None)
    assert (only_ck.result, only_ck.our_value, only_ck.our_source) == ("no_reference", None, None)
    assert _one("transport.pol", None, None) == []
    assert _one("transport.pol", "  ", "") == []


def test_core_rules_only_outside_in() -> None:
    assert rules_for("DE") == CORE_RULES
    assert rules_for(None) == CORE_RULES
    assert rules_for("in") == CORE_RULES + PACK_RULES["IN"]
    found = compare({"shipper.customs_id": Value("0304001234")}, [], {}, [], rules_for("AE"))
    assert found == []


def test_confirmed_and_field_id_come_from_the_checklist() -> None:
    fid = uuid.uuid4()
    [f] = compare(
        {"incoterm": Value("CIF", field_id=fid, confirmed=True)},
        [],
        {"incoterm": Value("FOB", source="MASTER")},
        [],
        IN_RULES,
    )
    assert (f.result, f.document_field_id, f.checklist_confirmed) == ("blocking", fid, True)


# ---------------------------------------------------------------- lines


def ck_line(
    idx: int,
    hs: str | None,
    desc: str | None,
    qty: str | None,
    unit: str | None = "KGS",
    amount: str | None = None,
) -> Line:
    return Line(
        ref=f"row:{idx}",
        hs=hs,
        description=desc,
        quantity=Decimal(qty) if qty else None,
        unit=unit,
        amount=Decimal(amount) if amount else None,
        field_ids={"line.quantity": uuid.uuid4()},
        confirmed={"line.quantity": True},
    )


def our_line(
    no: int, hs: str | None, desc: str, qty: str, unit: str = "KGM", amount: str | None = None
) -> Line:
    return Line(
        ref=f"line:{no}",
        hs=hs,
        description=desc,
        quantity=Decimal(qty),
        unit=unit,
        amount=Decimal(amount) if amount else None,
        source="MASTER",
    )


def _lines(ck: list[Line], ours: list[Line]) -> dict[tuple[str, str | None], Finding]:
    return {(f.field_key, f.row_ref): f for f in compare({}, ck, {}, ours, IN_RULES)}


def test_quantity_950_vs_1000() -> None:
    found = _lines(
        [ck_line(0, "0904.11.10", "Black pepper", "950", amount="5000")],
        [our_line(1, "09041110", "Black pepper", "1000", amount="5000")],
    )
    qty = found[("line.quantity", "line:1")]
    assert (qty.result, qty.rule) == ("blocking", "line_quantity")
    assert (qty.checklist_value, qty.our_value) == ("950 KGS", "1000 KGM")
    assert qty.checklist_confirmed is True
    assert found[("line.hs_code", "line:1")].result == "match"
    assert found[("line.amount", "line:1")].result == "match"


def test_same_hs_paired_by_description_not_position() -> None:
    ours = [
        our_line(1, "52052310", "Cotton yarn 30s combed", "1000"),
        our_line(2, "52052310", "Cotton yarn 40s carded", "2000"),
    ]
    ck = [
        ck_line(0, "5205.23", "COTTON YARN 40S CARDED", "2000"),
        ck_line(1, "5205.23", "COTTON YARN 30S COMBED", "1000"),
    ]
    pairs = pair_lines(ck, ours)
    assert [(c.ref if c else None, o.ref if o else None) for c, o in pairs] == [
        ("row:1", "line:1"),
        ("row:0", "line:2"),
    ]
    found = _lines(ck, ours)
    assert found[("line.quantity", "line:1")].result == "match"
    assert found[("line.quantity", "line:2")].result == "match"


def test_leftovers_pair_across_hs_by_description_only_when_similar() -> None:
    ours = [our_line(1, "52052310", "Cotton yarn 30s combed", "1000")]
    ck = [ck_line(0, "52052410", "Cotton yarn 30s combed", "1000")]
    found = _lines(ck, ours)
    assert found[("line.hs_code", "line:1")].result == "blocking"
    unrelated = _lines([ck_line(0, "84137010", "Centrifugal pump", "1000")], ours)
    assert unrelated[("line", "line:1")].rule == "line_missing"
    assert unrelated[("line", "row:0")].rule == "line_extra"


def test_extra_and_missing_lines() -> None:
    ours = [
        our_line(1, "09041110", "Black pepper", "1000"),
        our_line(2, "09083110", "Cardamom green", "200"),
    ]
    ck = [
        ck_line(0, "09041110", "Black pepper", "1000"),
        ck_line(1, "84137010", "Submersible pump", "3", unit="NOS"),
    ]
    found = _lines(ck, ours)
    missing = found[("line", "line:2")]
    assert (missing.result, missing.rule, missing.checklist_value) == (
        "blocking",
        "line_missing",
        None,
    )
    assert missing.our_value is not None
    assert "Cardamom" in missing.our_value
    extra = found[("line", "row:1")]
    assert (extra.result, extra.rule, extra.our_value) == ("blocking", "line_extra", None)
    assert extra.checklist_value is not None
    assert "pump" in extra.checklist_value


def test_unit_difference_blocks() -> None:
    found = _lines(
        [ck_line(0, "09041110", "Black pepper", "1", unit="MTS")],
        [our_line(1, "09041110", "Black pepper", "1", unit="KGM")],
    )
    assert found[("line.quantity", "line:1")].result == "blocking"
    same = _lines(
        [ck_line(0, "09041110", "Black pepper", "1", unit="kgs")],
        [our_line(1, "09041110", "Black pepper", "1", unit="KGM")],
    )
    assert same[("line.quantity", "line:1")].result == "match"


# ---------------------------------------------------------------- rounds


def _f(key: str, result: str, value: str | None, row: str | None = None) -> Finding:
    return Finding(key, row, result, "r", value, "x", None, None, False)


def test_round_statuses() -> None:
    previous = {
        ("invoice.number", None): ("blocking", "ask_broker", "SYN-1"),
        ("line.quantity", "line:1"): ("blocking", "ask_broker", "950 KGS"),
        ("transport.pol", None): ("match", None, "INNSA1"),
        ("incoterm", None): ("blocking", "broker_right", "CIF"),
        ("buyer.name", None): ("no_reference", None, "A"),
        ("goods.marks", None): ("match", None, "M"),
    }
    current = [
        _f("invoice.number", "match", "SYN-2"),
        _f("line.quantity", "blocking", "950 KGS", "line:1"),
        _f("transport.pol", "blocking", "INMUN1"),
        _f("incoterm", "blocking", "CIF"),
        _f("buyer.name", "check", "B"),
        _f("goods.marks", "match", "M"),
        _f("goods.hs_code", "blocking", "1"),
    ]
    assert round_statuses(previous, current) == {
        ("invoice.number", None): "fixed",
        ("line.quantity", "line:1"): "still_open",
        ("transport.pol", None): "changed_unasked",
        ("incoterm", None): None,
        ("buyer.name", None): "changed_unasked",
        ("goods.marks", None): None,
        ("goods.hs_code", None): None,
    }
    assert set(round_statuses({}, current).values()) == {None}


def test_single_letter_units_stay_as_written() -> None:
    # "M" can mean thousand as well as metre; "T" is ambiguous too: never mapped.
    assert unit_code("M") == "M"
    assert unit_code("T") == "T"
    assert unit_code("MTR") == "MTR"
    assert unit_code("mts") == "TNE"
    found = _lines(
        [ck_line(0, "52081100", "Cotton fabric", "1000", unit="M")],
        [our_line(1, "52081100", "Cotton fabric", "1000", unit="MTR")],
    )
    assert found[("line.quantity", "line:1")].result == "blocking"
