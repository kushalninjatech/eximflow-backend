"""Every check operator, its edge cases, and the engine's ordering and dedupe guarantees."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.rules_constants import CheckOperator, Severity, ShipmentTerm
from app.rules.checks.engine import display, equipment, run_checks, source_label
from app.rules.checks.model import (
    AMOUNT_DUE_FIELD,
    CheckInput,
    CheckRuleSpec,
    Finding,
    SourceValue,
)
from app.rules.lc.terms import LCTerms

AS_OF = date(2026, 12, 1)


def rule(
    operator: str, field: str = "x.value", sources: list[str] | None = None, **kw: Any
) -> CheckRuleSpec:
    data: dict[str, Any] = {
        "rule_key": f"t.{operator}",
        "name": f"Test {operator}",
        "field_key": field,
        "sources": sources or ["MASTER", "CI", "BL_DRAFT"],
        "operator": operator,
    }
    data.update(kw)
    return CheckRuleSpec.model_validate(data)


def run(
    r: CheckRuleSpec,
    fields: dict[str, dict[str, Any]],
    *,
    documents: list[str] | None = None,
    lc: LCTerms | None = None,
    as_of: date = AS_OF,
) -> list[Finding]:
    inp = CheckInput.model_validate({"fields": fields, "documents": documents or []})
    return run_checks(inp, [r], lc=lc, as_of=as_of)


def subjects(findings: list[Finding]) -> list[str | None]:
    return [f.subject_source for f in findings]


LC = LCTerms(
    lc_number="LC-1",
    currency="USD",
    amount=Decimal("100000"),
    tolerance_plus_pct=Decimal(10),
    tolerance_minus_pct=Decimal(10),
    issue_date=date(2026, 11, 1),
    expiry_date=date(2027, 1, 15),
    latest_shipment_date=date(2026, 12, 15),
    port_of_loading="NHAVA SHEVA, INDIA",
    port_of_discharge="HAMBURG",
    partial_shipments=ShipmentTerm.NOT_ALLOWED,
    transhipment=ShipmentTerm.NOT_ALLOWED,
    goods_description="ACETONE 99.5 PCT IN DRUMS",
)


# ---------------------------------------------------------------- model


def test_source_value_shorthand_and_full_form() -> None:
    assert SourceValue.model_validate("5205.23").value == "5205.23"
    assert SourceValue.model_validate({"45G1": 2}).value == {"45G1": 2}
    full = SourceValue.model_validate(
        {"value": 12, "document_id": "0192f0c8-0000-7000-8000-000000000001", "evidence_ref": "p1"}
    )
    assert (full.value, full.evidence_ref) == (12, "p1")
    assert SourceValue.model_validate(1.5).value == Decimal("1.5")
    assert SourceValue.model_validate(True).value is True


@pytest.mark.parametrize("value", [None, "", "   ", [], {}])
def test_empty_values(value: object) -> None:
    assert SourceValue.model_validate({"value": value}).is_empty


def test_present_sources_combine_documents_and_fields() -> None:
    inp = CheckInput.model_validate({"fields": {"a.b": {"CI": "1"}}, "documents": ["PL"]})
    assert inp.present_sources() == {"CI", "PL"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"operator": "numeric_tolerance", "params": {"tolerance_pct": "200"}},
        {"operator": "exact", "params": {"normalizer": "soundex"}},
        {"operator": "date_order", "params": {}},
        {"operator": "consistency", "params": {"kind": "gte"}},
        {"operator": "lc_term", "params": {"term": "currency"}},
        {"operator": "lc_term", "params": {"term": "nope"}, "only_when_lc": True},
        {"operator": "exact", "sources": ["CI", "CI"]},
        {"operator": "exact", "sources": []},
        {"operator": "exact", "sources": ["ci"]},
        {"operator": "exact", "field_key": "Bad Key"},
        {"operator": "exact", "params": {"unknown": True}},
        {"operator": "numeric_tolerance", "params": {"tolerance_abs": 0.5}},
    ],
)
def test_invalid_rules_are_rejected(overrides: dict[str, Any]) -> None:
    data: dict[str, Any] = {
        "rule_key": "t.x",
        "name": "x",
        "field_key": "a.b",
        "sources": ["CI", "PL"],
    }
    data.update(overrides)
    with pytest.raises(ValidationError):
        CheckRuleSpec.model_validate(data)


def test_params_are_stored_with_defaults() -> None:
    assert rule("exact").params == {
        "normalizer": "upper_strip_space",
        "prefix_match": False,
        "min_prefix": 6,
    }


# ---------------------------------------------------------------- comparison operators


def test_missing_values_are_not_discrepancies() -> None:
    for op in ("exact", "normalized_text", "numeric_tolerance", "as_set", "fuzzy_text"):
        assert run(rule(op), {"x.value": {"MASTER": "A"}}) == []
        assert run(rule(op), {"x.value": {"MASTER": "A", "CI": None, "BL_DRAFT": ""}}) == []
        assert run(rule(op), {}) == []


def test_sources_not_in_the_rule_are_ignored() -> None:
    assert run(rule("exact"), {"x.value": {"MASTER": "A", "PL": "B"}}) == []


@pytest.mark.parametrize(
    ("normalizer", "a", "b", "differs"),
    [
        ("trim", " a  b ", "a b", False),
        ("trim", "a", "A", True),
        ("upper", "deham", "DEHAM", False),
        ("upper_strip_space", "MSCU 123", "mscu123", False),
        ("alnum_upper", "DE-HAM", "de ham", False),
        ("digits_only", "5205.23", "520523", False),
        ("digits_only", "5205.23", "5205.24", True),
        ("date", "2026-11-12", "12 NOV 2026", False),
        ("date", "2026-11-12", "13 NOV 2026", True),
        ("hs_code", "5205.23.10", "52052310", False),
        ("un_number", "UN 1090", "1090", False),
        ("un_number", "UN1090", "un-1093", True),
        ("hazard_class", "Class 3", "3", False),
        ("hazard_class", "2.1", "2.2", True),
        ("container", "mscu 123456-5", "MSCU1234565", False),
    ],
)
def test_exact_normalizers(normalizer: str, a: str, b: str, differs: bool) -> None:
    r = rule("exact", params={"normalizer": normalizer})
    assert bool(run(r, {"x.value": {"MASTER": a, "CI": b}})) is differs


@pytest.mark.parametrize(
    ("a", "b", "differs"),
    [
        ("52052310", "5205.23", False),
        ("52052310", "5205.24", True),
        ("52052310", "52052390", True),
        ("5205", "520523", True),  # shorter than min_prefix: full comparison
    ],
)
def test_exact_prefix_match(a: str, b: str, differs: bool) -> None:
    r = rule("exact", params={"normalizer": "digits_only", "prefix_match": True})
    assert bool(run(r, {"x.value": {"MASTER": a, "CI": b}})) is differs


def test_exact_reports_both_sources_and_a_fix() -> None:
    r = rule("exact", field="goods.hs_code", params={"normalizer": "digits_only"})
    [f] = run(r, {"goods.hs_code": {"CI": "5205.23", "BL_DRAFT": "5205.24"}})
    assert f.subject_source == "BL_DRAFT"
    assert [(s.source, s.role, s.value) for s in f.sources] == [
        ("CI", "reference", "5205.23"),
        ("BL_DRAFT", "subject", "5205.24"),
    ]
    assert f.suggested_fix == "BL draft: HS code 5205.24 should be 5205.23 as per invoice."
    assert f.explanation == "BL draft shows HS code 5205.24; invoice shows 5205.23."
    assert f.severity is Severity.BLOCKING


def test_unreadable_values_are_info_not_blocking() -> None:
    r = rule("exact", params={"normalizer": "date"})
    [f] = run(r, {"x.value": {"MASTER": "2026-11-12", "CI": "12/11/2026"}})
    assert f.severity is Severity.INFO
    assert "couldn't be read" in f.explanation
    [f] = run(
        rule("exact", params={"normalizer": "digits_only"}),
        {"x.value": {"MASTER": "n/a", "CI": "5"}},
    )
    assert (f.severity, f.subject_source) == (Severity.INFO, "MASTER")


def test_each_mismatching_source_is_its_own_finding() -> None:
    findings = run(rule("exact"), {"x.value": {"MASTER": "A", "CI": "B", "BL_DRAFT": "C"}})
    assert subjects(findings) == ["BL_DRAFT", "CI"]


def test_two_documents_of_one_type_are_both_checked() -> None:
    findings = run(rule("exact"), {"x.value": {"MASTER": "A", "CI": "A", "CI#2": "B"}})
    assert subjects(findings) == ["CI#2"]
    assert source_label("CI#2") == "invoice (2)"


def test_reference_is_the_first_source_in_rule_order_with_a_value() -> None:
    r = rule("exact", sources=["MASTER", "CI", "BL_DRAFT"])
    [f] = run(r, {"x.value": {"CI": "A", "BL_DRAFT": "B"}})
    assert f.sources[0].source == "CI"


@pytest.mark.parametrize(
    ("a", "b", "drop", "differs"),
    [
        ("Busan Textile Co., Ltd.", "BUSAN TEXTILE CO LTD", False, False),
        ("Busan Textile Co., Ltd.", "Busan Textile Corp.", False, True),
        ("Busan Textile Co., Ltd.", "Busan Textile Corp.", True, False),
        ("Al Noor L.L.C.\nDubai", "AL NOOR LLC DUBAI", False, False),
    ],
)
def test_normalized_text(a: str, b: str, drop: bool, differs: bool) -> None:
    r = rule("normalized_text", params={"drop_legal_form": drop})
    assert bool(run(r, {"x.value": {"MASTER": a, "BL_DRAFT": b}})) is differs


def test_fuzzy_text_is_never_blocking() -> None:
    r = rule("fuzzy_text", params={"min_similarity": "0.9"})
    [f] = run(r, {"x.value": {"MASTER": "cotton yarn", "CI": "polyester fabric"}})
    assert f.severity is Severity.WARNING
    assert "similar" in f.explanation
    info = rule("fuzzy_text", severity="info")
    [f] = run(info, {"x.value": {"MASTER": "cotton yarn", "CI": "polyester fabric"}})
    assert f.severity is Severity.INFO
    assert run(r, {"x.value": {"MASTER": "Cotton yarn", "CI": "COTTON YARN."}}) == []


@pytest.mark.parametrize(
    ("params", "a", "b", "differs"),
    [
        ({}, "12500", "12,500.00 KGS", False),
        ({}, "12500", "12500.01", True),
        ({"tolerance_abs": "0.5"}, "100", "100.5", False),
        ({"tolerance_abs": "0.5"}, "100", "100.51", True),
        ({"tolerance_pct": "1"}, "1000", "1010", False),
        ({"tolerance_pct": "1"}, "1000", "989", True),
        ({"tolerance_abs": "20", "tolerance_pct": "1"}, "1000", "1020", False),
    ],
)
def test_numeric_tolerance(params: dict[str, str], a: str, b: str, differs: bool) -> None:
    r = rule("numeric_tolerance", params=params)
    assert bool(run(r, {"x.value": {"MASTER": a, "CI": b}})) is differs


def test_numeric_explains_the_difference_and_reads_ints_and_decimals() -> None:
    [f] = run(rule("numeric_tolerance"), {"x.value": {"MASTER": 12500, "CI": "12650 KG"}})
    assert "difference 150, allowed 0" in f.explanation
    assert (
        run(rule("numeric_tolerance"), {"x.value": {"MASTER": Decimal("1.50"), "CI": "1.5"}}) == []
    )
    [f] = run(rule("numeric_tolerance"), {"x.value": {"MASTER": "abc", "CI": "1"}})
    assert f.severity is Severity.INFO
    [f] = run(rule("numeric_tolerance"), {"x.value": {"MASTER": "1", "CI": True}})
    assert (f.severity, f.subject_source) == (Severity.INFO, "CI")


def test_as_set_ignores_order_case_and_format() -> None:
    r = rule("as_set", params={"normalizer": "container"})
    same = {"MASTER": ["MSCU1234565", "TGHU7654321"], "CI": "tghu 765432-1, mscu1234565"}
    assert run(r, {"x.value": same}) == []


def test_as_set_reports_missing_and_extra() -> None:
    r = rule("as_set", params={"normalizer": "container"})
    [f] = run(r, {"x.value": {"MASTER": ["AAAU1", "BBBU2"], "BL_DRAFT": ["AAAU1", "CCCU3"]}})
    assert "missing BBBU2" in f.explanation
    assert "not in master data: CCCU3" in f.explanation
    [f] = run(rule("as_set", params={"normalizer": "text"}), {"x.value": {"MASTER": "a", "CI": 5}})
    assert f.severity is Severity.INFO


# ---------------------------------------------------------------- presence


def test_presence_only_flags_documents_that_are_part_of_the_check() -> None:
    r = rule(
        "presence",
        field="notify.text",
        sources=["MASTER", "BL_DRAFT", "BL"],
        params={"only_if_present_in": "MASTER"},
    )
    fields = {"notify.text": {"MASTER": "Hanbit Customs Co"}}
    [f] = run(r, fields, documents=["BL_DRAFT"])
    assert f.subject_source == "BL_DRAFT"
    assert f.suggested_fix == "BL draft: add the notify party Hanbit Customs Co as per master data."
    assert [s.role for s in f.sources] == ["reference", "subject"]
    assert run(r, fields) == []  # no BL in this check
    assert run(r, {"notify.text": {"MASTER": "X", "BL_DRAFT": "X"}}) == []


def test_presence_without_an_anchor() -> None:
    r = rule("presence", field="lc.number", sources=["CI", "PL"])
    findings = run(r, {"lc.number": {"CI": "LC-1", "PL": " "}})
    assert subjects(findings) == ["PL"]
    assert findings[0].suggested_fix == "Packing list: add the LC number."


def test_presence_needs_the_anchor_value() -> None:
    r = rule("presence", sources=["MASTER", "BL"], params={"only_if_present_in": "MASTER"})
    assert run(r, {}, documents=["BL", "MASTER"]) == []


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("relation", "a", "b", "ok"),
    [
        ("<=", "2026-12-08", "2027-01-08", True),
        ("<=", "2026-12-08", "2026-12-08", True),
        ("<", "2026-12-08", "2026-12-08", False),
        ("==", "2026-12-08", "08 DEC 2026", True),
        (">=", "2026-12-08", "2026-12-09", False),
        (">", "2026-12-09", "2026-12-08", True),
    ],
)
def test_date_order_within_a_source(relation: str, a: str, b: str, ok: bool) -> None:
    r = rule(
        "date_order",
        field="transport.etd",
        sources=["BOOKING"],
        params={"other_field": "transport.eta", "relation": relation},
    )
    findings = run(r, {"transport.etd": {"BOOKING": a}, "transport.eta": {"BOOKING": b}})
    assert (findings == []) is ok


def test_date_order_against_another_source() -> None:
    r = rule(
        "date_order",
        field="certificate.date",
        sources=["COA", "PHYTO"],
        params={
            "other_field": "transport.shipped_on_board_date",
            "other_source": "BL",
            "relation": "<=",
        },
    )
    fields = {
        "certificate.date": {"COA": "2026-12-01", "PHYTO": "2026-12-20"},
        "transport.shipped_on_board_date": {"BL": "2026-12-10"},
    }
    [f] = run(r, fields)
    assert f.subject_source == "PHYTO"
    assert "must be on or before on-board date 2026-12-10" in f.explanation
    assert run(r, {"certificate.date": {"COA": "2026-12-30"}}) == []  # no BL: nothing to compare


def test_date_order_unreadable() -> None:
    r = rule("date_order", field="a.d", sources=["CI"], params={"other_field": "b.d"})
    [f] = run(r, {"a.d": {"CI": "soon"}, "b.d": {"CI": "2026-01-01"}})
    assert f.severity is Severity.INFO
    [f] = run(r, {"a.d": {"CI": "2026-01-01"}, "b.d": {"CI": "later"}})
    assert f.severity is Severity.INFO
    assert run(r, {"a.d": {"CI": "2026-01-01"}}) == []


# ---------------------------------------------------------------- consistency


def test_gross_not_below_net() -> None:
    r = rule(
        "consistency",
        field="goods.gross_weight_kg",
        sources=["MASTER", "PL"],
        params={"kind": "gte", "other_field": "goods.net_weight_kg"},
    )
    fields = {
        "goods.gross_weight_kg": {"MASTER": "1000", "PL": "900 KG"},
        "goods.net_weight_kg": {"MASTER": "950", "PL": "950"},
    }
    [f] = run(r, fields)
    assert f.subject_source == "PL"
    assert f.explanation == "Packing list gross weight (kg) 900 is less than net weight (kg) 950."


def test_lte_and_unreadable_and_missing_other() -> None:
    r = rule(
        "consistency", field="a.n", sources=["CI"], params={"kind": "lte", "other_field": "b.n"}
    )
    assert subjects(run(r, {"a.n": {"CI": "5"}, "b.n": {"CI": "4"}})) == ["CI"]
    assert run(r, {"a.n": {"CI": "4"}, "b.n": {"CI": "4"}}) == []
    assert run(r, {"a.n": {"CI": "4"}}) == []
    [f] = run(r, {"a.n": {"CI": "x"}, "b.n": {"CI": "4"}})
    assert f.severity is Severity.INFO
    [f] = run(r, {"a.n": {"CI": "4"}, "b.n": {"CI": "x"}})
    assert f.severity is Severity.INFO


def test_container_count_against_booking_equipment() -> None:
    r = rule(
        "consistency",
        field="container.numbers",
        sources=["BL_DRAFT"],
        params={
            "kind": "count_matches",
            "other_field": "container.equipment",
            "other_source": "BOOKING",
        },
    )
    fields = {
        "container.numbers": {"BL_DRAFT": ["A1", "B2"]},
        "container.equipment": {"BOOKING": {"45G1": 2, "22G1": 1}},
    }
    [f] = run(r, fields)
    assert f.explanation == "BL draft lists 2 containers; booking has 3."
    fields["container.equipment"]["BOOKING"] = "3"
    assert len(run(r, fields)) == 1
    fields["container.equipment"]["BOOKING"] = {"45G1": 2}
    assert run(r, fields) == []
    assert run(r, {"container.numbers": {"BL_DRAFT": ["A1"]}}) == []
    fields["container.equipment"]["BOOKING"] = "lots"
    assert run(r, fields)[0].severity is Severity.INFO


def test_equipment_matches() -> None:
    r = rule(
        "consistency",
        field="container.equipment",
        sources=["BOOKING", "BL_DRAFT"],
        params={"kind": "equipment_matches"},
    )
    ok = {"container.equipment": {"BOOKING": {"45G1": 2, "22G1": 0}, "BL_DRAFT": "2 x 45g1"}}
    assert run(r, ok) == []
    bad = {"container.equipment": {"BOOKING": {"45G1": 2}, "BL_DRAFT": "1x45G1, 1x45R1"}}
    [f] = run(r, bad)
    assert "1 x 45G1, 1 x 45R1" in f.explanation
    unreadable = {"container.equipment": {"BOOKING": {"45G1": 2}, "BL_DRAFT": "two boxes"}}
    assert run(r, unreadable)[0].severity is Severity.INFO
    assert (
        run(r, {"container.equipment": {"BOOKING": "?", "BL_DRAFT": "1x45G1"}})[0].subject_source
        == "BOOKING"
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"45g1": 2}, {"45G1": 2}),
        ("2x45G1, 1X22G1", {"45G1": 2, "22G1": 1}),
        ({"45G1": -1}, None),
        ({"45G1": True}, None),
        ("", None),
        (5, None),
    ],
)
def test_equipment_parsing(value: object, expected: dict[str, int] | None) -> None:
    assert equipment(value) == expected


# ---------------------------------------------------------------- letter of credit terms


def lc_rule(term: str, field: str, sources: list[str], **kw: Any) -> CheckRuleSpec:
    return rule(
        "lc_term", field=field, sources=sources, params={"term": term}, only_when_lc=True, **kw
    )


def test_lc_rules_are_skipped_without_an_lc() -> None:
    r = lc_rule("amount_within_tolerance", "invoice.amount", ["CI"])
    assert run(r, {"invoice.amount": {"CI": "999999"}}) == []


@pytest.mark.parametrize(
    ("amount", "flagged"),
    [("110,000.00", False), ("110000.01", True), ("50000", False), ("abc", None)],
)
def test_lc_amount_within_tolerance(amount: str, flagged: bool | None) -> None:
    r = lc_rule("amount_within_tolerance", "invoice.amount", ["CI"])
    findings = run(r, {"invoice.amount": {"CI": amount}}, lc=LC)
    if flagged is None:
        assert findings[0].severity is Severity.INFO
        return
    assert bool(findings) is flagged
    if flagged:
        assert "maximum USD 110000.00" in findings[0].explanation
        assert findings[0].sources[0].role == "lc"


@pytest.mark.parametrize(
    ("total", "due", "flagged"),
    [
        # ISBP 745: the invoice deducts an advance; what is due (drawn) is within the credit.
        ("150000.00", "105000.00", False),
        ("150000.00", "110000.01", True),
        # No deduction shown: the total is what is drawn.
        ("105000.00", None, False),
        # A "due" above the total is not a deduction: the total is compared.
        ("120000.00", "130000.00", True),
        # An unreadable "due" doesn't hide the total.
        ("120000.00", "n/a", True),
    ],
)
def test_lc_amount_compares_what_is_due_after_an_advance(
    total: str, due: str | None, flagged: bool
) -> None:
    r = lc_rule("amount_within_tolerance", "invoice.amount", ["CI"])
    fields: dict[str, dict[str, str]] = {"invoice.amount": {"CI": total}}
    if due is not None:
        fields[AMOUNT_DUE_FIELD] = {"CI": due}
    findings = run(r, fields, lc=LC)
    assert bool(findings) is flagged
    if flagged and due == "110000.01":
        assert "110000.01" in findings[0].explanation
        assert findings[0].sources[1].value == "110000.01"


def test_lc_currency() -> None:
    r = lc_rule("currency", "invoice.currency", ["CI"])
    assert run(r, {"invoice.currency": {"CI": "usd"}}, lc=LC) == []
    [f] = run(r, {"invoice.currency": {"CI": "EUR"}}, lc=LC)
    assert f.suggested_fix == "Invoice: invoice in USD as per the LC (32B)."


@pytest.mark.parametrize(("shipped", "late"), [("2026-12-15", False), ("16 DEC 2026", True)])
def test_lc_latest_shipment(shipped: str, late: bool) -> None:
    r = lc_rule("latest_shipment", "transport.shipped_on_board_date", ["BL"])
    assert bool(run(r, {"transport.shipped_on_board_date": {"BL": shipped}}, lc=LC)) is late
    no_44c = LC.model_copy(update={"latest_shipment_date": None})
    assert run(r, {"transport.shipped_on_board_date": {"BL": "2030-01-01"}}, lc=no_44c) == []


@pytest.mark.parametrize(
    ("term", "value", "lc_port", "flagged"),
    [
        ("port_of_loading", "NHAVA SHEVA", "NHAVA SHEVA, INDIA", False),
        ("port_of_loading", "Nhava Sheva, Maharashtra, India", "NHAVA SHEVA, INDIA", False),
        ("port_of_loading", "MUNDRA", "NHAVA SHEVA, INDIA", True),
        ("port_of_loading", "MUNDRA", "ANY PORT IN INDIA", False),
        ("port_of_discharge", "HAMBURG", "HAMBURG", False),
        ("port_of_discharge", "BREMEN", "HAMBURG", True),
        ("port_of_discharge", "...", "HAMBURG", True),
    ],
)
def test_lc_ports(term: str, value: str, lc_port: str, flagged: bool) -> None:
    field = "transport.pol" if term == "port_of_loading" else "transport.pod"
    lc = LC.model_copy(update={term: lc_port})
    assert bool(run(lc_rule(term, field, ["BL"]), {field: {"BL": value}}, lc=lc)) is flagged
    no_port = LC.model_copy(update={term: None})
    assert run(lc_rule(term, field, ["BL"]), {field: {"BL": value}}, lc=no_port) == []


def test_lc_presentation_period() -> None:
    r = lc_rule("presentation_period", "transport.shipped_on_board_date", ["BL"])
    fields: dict[str, dict[str, Any]] = {"transport.shipped_on_board_date": {"BL": "2026-12-01"}}
    assert run(r, fields, lc=LC, as_of=date(2026, 12, 22)) == []
    [f] = run(r, fields, lc=LC, as_of=date(2026, 12, 23))
    assert "by 2026-12-22 (21 days after shipment" in f.explanation
    # The presentation date, when known, wins over as_of.
    fields["presentation.date"] = {"PRESENTATION": "2026-12-20"}
    assert run(r, fields, lc=LC, as_of=date(2027, 3, 1)) == []
    # Expiry caps the period.
    shipped_late = {"transport.shipped_on_board_date": {"BL": "2027-01-10"}}
    assert run(r, shipped_late, lc=LC, as_of=date(2027, 1, 16))
    assert (
        run(r, {"transport.shipped_on_board_date": {"BL": "?"}}, lc=LC)[0].severity is Severity.INFO
    )
    no_expiry = LC.model_copy(update={"expiry_date": None})
    [f] = run(r, shipped_late, lc=no_expiry, as_of=date(2027, 2, 1))
    assert "within expiry -" in f.explanation


def test_lc_expiry() -> None:
    r = lc_rule("expiry", "presentation.date", ["PRESENTATION"])
    assert run(r, {}, lc=LC, as_of=date(2027, 1, 15)) == []
    [f] = run(r, {}, lc=LC, as_of=date(2027, 1, 16))
    assert f.explanation == "The LC expired on 2027-01-15; it is now 2027-01-16."
    [f] = run(r, {"presentation.date": {"PRESENTATION": "2027-02-01"}}, lc=LC)
    assert f.subject_source == "PRESENTATION"
    assert run(r, {"presentation.date": {"PRESENTATION": "x"}}, lc=LC)[0].severity is Severity.INFO
    assert run(r, {}, lc=LC.model_copy(update={"expiry_date": None}), as_of=date(2099, 1, 1)) == []


@pytest.mark.parametrize(
    ("value", "flagged"),
    [(True, False), ("clean", False), (False, True), ("claused", True), ("??", False)],
)
def test_lc_clean_bl(value: object, flagged: bool) -> None:
    r = lc_rule("clean", "transport.clean", ["BL"])
    assert bool(run(r, {"transport.clean": {"BL": value}}, lc=LC)) is flagged


@pytest.mark.parametrize(
    ("term", "field", "allowed", "value", "flagged"),
    [
        ("transhipment", "transport.transhipment", ShipmentTerm.NOT_ALLOWED, True, True),
        ("transhipment", "transport.transhipment", ShipmentTerm.NOT_ALLOWED, False, False),
        ("transhipment", "transport.transhipment", ShipmentTerm.ALLOWED, True, False),
        ("partial_shipments", "shipment.partial", ShipmentTerm.NOT_ALLOWED, "YES", True),
        ("partial_shipments", "shipment.partial", ShipmentTerm.CONDITIONAL, "YES", False),
    ],
)
def test_lc_shipment_terms(
    term: str, field: str, allowed: ShipmentTerm, value: object, flagged: bool
) -> None:
    lc = LC.model_copy(update={term: allowed})
    assert bool(run(lc_rule(term, field, ["BL"]), {field: {"BL": value}}, lc=lc)) is flagged


def test_lc_goods_correspond() -> None:
    r = lc_rule("goods_correspond", "goods.description", ["CI"])
    ok = "Acetone 99.5 pct, in drums of 200 ltr; 20 MT"
    assert run(r, {"goods.description": {"CI": ok}}, lc=LC) == []
    [f] = run(r, {"goods.description": {"CI": "Acetone 99.5 pct"}}, lc=LC)
    assert f.explanation.endswith("missing DRUMS.")
    assert (
        run(
            r,
            {"goods.description": {"CI": "x"}},
            lc=LC.model_copy(update={"goods_description": None}),
        )
        == []
    )


def test_lc_number() -> None:
    r = lc_rule("lc_number", "lc.number", ["CI", "BL"])
    findings = run(r, {"lc.number": {"CI": "lc-1", "BL": "LC-2"}}, lc=LC)
    assert subjects(findings) == ["BL"]


# ---------------------------------------------------------------- engine guarantees


def test_inactive_rules_do_not_run() -> None:
    r = rule("exact", is_active=False)
    assert run(r, {"x.value": {"MASTER": "A", "CI": "B"}}) == []


def test_findings_are_ordered_blocking_first_and_deduplicated() -> None:
    blocking = rule("exact", rule_key="z.block")
    warning = rule("exact", rule_key="a.warn", severity="warning")
    inp = CheckInput.model_validate({"fields": {"x.value": {"MASTER": "A", "CI": "B"}}})
    findings = run_checks(inp, [warning, blocking, blocking], lc=None, as_of=AS_OF)
    assert [(f.rule_key, f.severity) for f in findings] == [
        ("z.block", Severity.BLOCKING),
        ("a.warn", Severity.WARNING),
    ]


def test_fingerprint_is_stable_and_value_sensitive() -> None:
    a = run(rule("exact"), {"x.value": {"MASTER": "A", "CI": "B"}})[0]
    b = run(rule("exact"), {"x.value": {"CI": "B", "MASTER": "A"}})[0]
    c = run(rule("exact"), {"x.value": {"MASTER": "A", "CI": "C"}})[0]
    assert a.fingerprint == b.fingerprint != c.fingerprint
    assert len(a.fingerprint) == 32


def test_unknown_field_and_source_labels_fall_back_to_codes() -> None:
    [f] = run(rule("exact", sources=["ZZ", "YY"]), {"x.value": {"ZZ": "1", "YY": "2"}})
    assert f.explanation == "YY shows x.value 2; ZZ shows 1."
    assert source_label("PHYTO") == "Phytosanitary certificate"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (True, "yes"),
        (False, "no"),
        (Decimal("12500.000"), "12500"),
        (Decimal("1.50"), "1.50"),
        (["a", "b"], "a, b"),
        ({"45G1": 2, "22G1": 1}, "1 x 22G1, 2 x 45G1"),
        (date(2026, 1, 2), "2026-01-02"),
        (" x ", "x"),
    ],
)
def test_display(value: object, text: str) -> None:
    assert display(value) == text


def test_every_operator_has_an_implementation() -> None:
    from app.rules.checks.engine import _OPERATORS

    assert set(_OPERATORS) | {CheckOperator.LC_TERM} == set(CheckOperator)


def test_validator_backed_normalizer_reports_unreadable() -> None:
    [f] = run(
        rule("exact", params={"normalizer": "un_number"}),
        {"x.value": {"MASTER": "1090", "CI": "n/a"}},
    )
    assert (f.severity, f.subject_source) == (Severity.INFO, "CI")
