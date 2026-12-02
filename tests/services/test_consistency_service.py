"""The consistency view's pure parts (ADR 0125): source values from records, rows and cells from
the field matrix and the check engine's findings, and decisions joined from discrepancies."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

from app.core.rules_constants import Severity
from app.models.check import Discrepancy
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.letter_of_credit import LetterOfCredit
from app.models.shipment import Shipment
from app.models.shipment_execution import TransportDocument
from app.rules.checks.engine import run_checks
from app.rules.checks.model import CheckInput
from app.rules.starter import starter_check_rules
from app.schemas.consistency import ConsistencyColumn
from app.services.compose.matrix import Source, build_matrix
from app.services.compose.sample import sample_master
from app.services.consistency_service import (
    _decisions,
    _rows,
    _transport_key,
    declaration_values,
    lc_values,
    master_columns,
    transport_values,
)


def col(source: str, kind: str = "document") -> ConsistencyColumn:
    return ConsistencyColumn(
        source=source,
        kind=kind,
        label=source,
        core=True,
        present=True,
    )


def ns(**kw: Any) -> Any:
    return SimpleNamespace(**kw)


# ---------------------------------------------------------------- values from records


def test_master_columns_match_what_documents_print() -> None:
    master = sample_master()
    shipment = cast(
        Shipment,
        ns(
            incoterm="CIF",
            consignee_text="X",
            consignee_id=None,
            notify_text=None,
            notify_party_id=uuid.uuid4(),
        ),
    )
    values, booking = master_columns(master, shipment)
    assert values["consignee.text"] == "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG"
    assert values["incoterm"] == "CIF"
    assert values["shipper.name"] == "Synthetic Exports & Co. Pvt Ltd"
    assert values["invoice.amount"] == Decimal("22450.00")
    assert values["container.numbers"] == ["MSKU1234565"]
    assert booking == {
        "transport.vessel": "SYNTHETIC STAR",
        "transport.etd": "2026-12-10",
        "transport.voyage": "026W",
        "booking.number": "BKG-SYN-1",
        "transport.eta": "2027-01-05",
    }


def test_an_unnamed_consignee_is_not_master_data() -> None:
    shipment = cast(
        Shipment,
        ns(
            incoterm="CIF",
            consignee_text=None,
            consignee_id=None,
            notify_text=None,
            notify_party_id=None,
        ),
    )
    values, _ = master_columns(sample_master(), shipment)
    assert "consignee.text" not in values
    assert "notify.text" not in values


def test_master_columns_without_goods_use_the_shipment_row() -> None:
    shipment = cast(
        Shipment,
        ns(
            incoterm="FOB",
            consignee_text=" TO ORDER \n\n HAMBURG ",
            notify_text=None,
            pol="INNSA",
            pod=None,
            value_currency="USD",
        ),
    )
    values, booking = master_columns(None, shipment)
    assert values == {
        "incoterm": "FOB",
        "consignee.text": "TO ORDER\nHAMBURG",
        "transport.pol": "INNSA",
        "invoice.currency": "USD",
    }
    assert booking == {}


def test_lc_values_carry_the_credits_terms() -> None:
    lc = cast(
        LetterOfCredit,
        ns(
            lc_number="SYNLC1",
            currency="USD",
            amount=Decimal("25000"),
            port_of_loading="ANY INDIAN PORT",
            port_of_discharge=None,
            goods_description="ACETONE",
            latest_shipment_date=date(2027, 11, 30),
            expiry_date=date(2027, 12, 31),
        ),
    )
    values = lc_values(lc)
    assert values["transport.shipped_on_board_date"] == "2027-11-30"
    assert values["presentation.date"] == "2027-12-31"
    assert values["transport.pod"] is None


def test_a_declaration_value_is_the_invoice_amount_only_on_the_same_terms() -> None:
    declaration = cast(
        CustomsDeclaration,
        ns(
            number="1234567",
            declaration_date=date(2026, 11, 20),
            currency="USD",
            value=Decimal("19000"),
            value_basis="FOB",
        ),
    )
    lines = [
        cast(CustomsDeclarationLine, ns(tariff_code="29141100")),
        cast(CustomsDeclarationLine, ns(tariff_code="29141100")),
    ]
    fob = declaration_values(declaration, lines, "FOB")
    assert fob["invoice.amount"] == Decimal("19000")
    assert fob["customs.value"] == Decimal("19000")
    assert fob["goods.hs_code"] == "29141100"
    cif = declaration_values(
        declaration, [*lines, cast(CustomsDeclarationLine, ns(tariff_code=None))], "CIF"
    )
    assert cif["invoice.amount"] is None
    assert cif["goods.hs_code"] is None


def test_transport_records_by_type_and_state() -> None:
    def record(code: str, status: str) -> TransportDocument:
        return cast(
            TransportDocument,
            ns(
                document_type_code=code,
                status=status,
                number="X1",
                on_board_date=date(2026, 12, 1),
                issue_date=None,
                freight_terms="prepaid",
            ),
        )

    assert _transport_key(record("BL", "draft")) == "BL_DRAFT"
    assert _transport_key(record("BL", "draft_approved")) == "BL_DRAFT"
    assert _transport_key(record("BL", "issued")) == "BL"
    assert _transport_key(record("AWB", "draft")) == "AWB"
    assert transport_values(record("AWB", "issued"))["transport.awb_number"] == "X1"
    assert transport_values(record("BL", "issued"))["transport.bl_number"] == "X1"


# ---------------------------------------------------------------- rows


def _discrepancy(**kw: Any) -> Discrepancy:
    base = {
        "id": uuid.uuid4(),
        "status": "open",
        "fingerprint": "f",
        "rule_key": "r",
        "field_key": "k",
        "subject_source": "CI",
    }
    return cast(Discrepancy, ns(**{**base, **kw}))


def test_decisions_prefer_the_fingerprint_then_the_open_one() -> None:
    accepted = _discrepancy(status="accepted", fingerprint="a")
    opened = _discrepancy(status="open", fingerprint="b")
    fixed = _discrepancy(status="fixed", fingerprint="c")
    by_fp, by_rule = _decisions([accepted, opened, fixed])
    assert set(by_fp) == {"a", "b"}
    assert by_rule[("r", "k", "CI")] is opened


def _view(sources: list[Source], lc: Any = None) -> tuple[list[Any], Any, list[ConsistencyColumn]]:
    columns = [col(s.key, "master" if s.key == "MASTER" else "document") for s in sources]
    matrix = build_matrix(sources)
    findings = run_checks(
        CheckInput(fields=matrix, documents=[s.key for s in sources if s.key != "MASTER"]),
        list(starter_check_rules()),
        lc=lc,
        as_of=date(2026, 12, 1),
    )
    rows, summary = _rows(columns, matrix, findings, [])
    return rows, summary, columns


def test_a_mismatch_marks_the_subject_and_its_reference() -> None:
    rows, summary, _columns = _view(
        [
            Source("MASTER", {"goods.gross_weight_kg": Decimal("17250.5")}),
            Source("PL", {"goods.gross_weight_kg": Decimal("17250.5")}),
            Source("BL_DRAFT", {"goods.gross_weight_kg": Decimal("17300")}),
        ]
    )
    [row] = rows
    assert (row.field_key, row.label, row.status, row.severity) == (
        "goods.gross_weight_kg",
        "Gross weight (kg)",
        "mismatch",
        Severity.BLOCKING,
    )
    master, pl, bl = row.cells
    assert (master.status, [f.role for f in master.flags]) == ("ok", ["reference"])
    assert (pl.status, pl.flags) == ("ok", [])
    assert (bl.status, bl.value, bl.severity) == ("mismatch", "17300", Severity.BLOCKING)
    [flag] = bl.flags
    assert (flag.rule_key, flag.discrepancy_id, flag.decision) == (
        "weight.gross.consistent",
        None,
        None,
    )
    assert (summary.blocking, summary.mismatched_fields, summary.unrecorded) == (1, 1, 1)


def test_presence_findings_mark_the_empty_cell_missing() -> None:
    rows, _summary, _ = _view(
        [
            Source("MASTER", {"notify.text": "SYNTHETIC BROKERS"}),
            Source("BL", {"consignee.text": "TO ORDER"}),
        ]
    )
    notify = next(r for r in rows if r.field_key == "notify.text")
    master, bl = notify.cells
    assert bl.status == "missing"
    assert bl.value is None
    assert {f.rule_key for f in bl.flags} == {"notify.present"}
    assert master.status == "ok"


def test_rows_only_for_fields_a_document_shows_in_reading_order() -> None:
    rows, summary, _ = _view(
        [
            Source("MASTER", {"incoterm": "FOB", "invoice.currency": "USD"}),
            Source("CI", {"invoice.currency": "USD", "consignee.text": "X"}),
        ]
    )
    assert [r.field_key for r in rows] == ["consignee.text", "invoice.currency"]
    assert all(r.status == "ok" for r in rows)
    assert summary.fields == 2
    assert summary.mismatched_fields == 0


def test_lc_terms_flag_the_lc_column() -> None:
    from app.rules.lc.terms import LCTerms

    terms = LCTerms(
        lc_number="SYNLC1",
        currency="USD",
        amount=Decimal("1000"),
        latest_shipment_date=date(2026, 11, 30),
    )
    rows, _summary, _ = _view(
        [
            Source("CI", {"invoice.amount": Decimal("2000"), "invoice.currency": "USD"}),
            Source("LC", {"invoice.amount": Decimal("1000")}),
        ],
        lc=terms,
    )
    amount = next(r for r in rows if r.field_key == "invoice.amount")
    ci, lc = amount.cells
    assert ci.status == "mismatch"
    assert [f.role for f in lc.flags] == ["lc"]
    assert lc.status == "ok"


def test_recorded_discrepancies_give_their_id_and_decision() -> None:
    sources = [
        Source("MASTER", {"transport.pol": "INNSA"}),
        Source("CI", {"transport.pol": "INMUN"}),
    ]
    columns = [col("MASTER", "master"), col("CI")]
    matrix = build_matrix(sources)
    findings = run_checks(
        CheckInput(fields=matrix, documents=["CI"]),
        list(starter_check_rules()),
        lc=None,
        as_of=date(2026, 12, 1),
    )
    [finding] = findings
    recorded = _discrepancy(
        status="accepted", fingerprint=finding.fingerprint, rule_key=finding.rule_key
    )
    rows, summary = _rows(columns, matrix, findings, [recorded])
    [flag] = rows[0].cells[1].flags
    assert (flag.discrepancy_id, flag.decision) == (recorded.id, "accepted")
    assert summary.unrecorded == 0
    assert summary.open_discrepancies == 0


def test_records_without_their_document_raise_no_presence_findings() -> None:
    from app.services.check_service import without_presence_on
    from app.services.consistency_service import _Column, _record_only

    columns = [
        _Column("BL_DRAFT", "transport_document", "BL"),
        _Column("EXPORT_DECL", "customs_declaration", "SB"),
        _Column("BL", "transport_document", "BL", document_id=uuid.uuid4()),
        _Column("CI", "document", "CI", document_id=uuid.uuid4()),
    ]
    assert _record_only(columns) == {"BL_DRAFT", "EXPORT_DECL"}
    sources = [
        Source("MASTER", {"consignee.text": "TO ORDER", "goods.gross_weight_kg": Decimal("10")}),
        Source("BL_DRAFT", {"transport.bl_number": "X1", "goods.gross_weight_kg": Decimal("11")}),
    ]
    matrix = build_matrix(sources)
    findings = run_checks(
        CheckInput(fields=matrix, documents=["BL_DRAFT"]),
        list(starter_check_rules()),
        lc=None,
        as_of=date(2026, 12, 1),
    )
    assert {f.rule_key for f in findings} >= {"consignee.present", "weight.gross.consistent"}
    kept = without_presence_on(findings, {"BL_DRAFT"})
    assert {f.rule_key for f in kept} == {"weight.gross.consistent"}
    assert without_presence_on(findings, set()) == findings
