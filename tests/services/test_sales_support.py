"""Pure pieces of the C1 sales services (ADRs 0087-0089): the margin gate, the buyer response
outcome, order line diffs and redaction, unit conversion for fulfilment, the document status of
an order's requirement, the pipeline's per-currency conversion, schema validation and numbering."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.order_constants import QuotationStatus
from app.core.sales_constants import (
    MarginApprovalStatus,
    PipelineKind,
    ResponseDecision,
    ResponseOutcome,
)
from app.models.orders import Quotation
from app.repositories.sales import DocumentFact, PipelineStat
from app.schemas.compose import GenerateRequest
from app.schemas.orders import SalesOrderAmendChanges
from app.schemas.sales import (
    CostElementIn,
    CostingRequest,
    FxRateIn,
    FxUsed,
    LineCancelRequest,
    ResponseLineIn,
)
from app.services.compose_service import quotation_number
from app.services.cost_sheet_service import _params
from app.services.order_support import margin_gate
from app.services.payments.matching import FxRate
from app.services.pipeline_service import PipelineService
from app.services.quotation_service import response_outcome
from app.services.sales_order_service import _document_status, _in_unit, _line_diff, _redact

D = Decimal


def quotation(
    margin: str | None, status: MarginApprovalStatus | None = None, approved: str | None = None
) -> Quotation:
    return cast(
        Quotation,
        SimpleNamespace(
            margin_pct=None if margin is None else D(margin),
            margin_approval_status=status.value if status else None,
            margin_approval_pct=None if approved is None else D(approved),
            status=QuotationStatus.DRAFT.value,
        ),
    )


# ---------------------------------------------------------------- the margin gate


@pytest.mark.parametrize(
    ("margin", "floor", "status", "approved", "below", "required"),
    [
        ("12", "10", None, None, False, False),
        ("10", "10", None, None, False, False),
        ("9.99", "10", None, None, True, True),
        ("9", None, None, None, False, False),
        (None, "10", None, None, False, False),  # unknown margin: not gated
        ("9", "10", MarginApprovalStatus.REQUESTED, None, True, True),
        ("9", "10", MarginApprovalStatus.REJECTED, None, True, True),
        ("9", "10", MarginApprovalStatus.APPROVED, "9", True, False),
        ("9.5", "10", MarginApprovalStatus.APPROVED, "9", True, False),
        ("8", "10", MarginApprovalStatus.APPROVED, "9", True, True),  # lower than approved
        ("-5", "0", MarginApprovalStatus.APPROVED, "-5", True, False),
    ],
)
def test_margin_gate(
    margin: str | None,
    floor: str | None,
    status: MarginApprovalStatus | None,
    approved: str | None,
    below: bool,
    required: bool,
) -> None:
    gate = margin_gate(quotation(margin, status, approved), None if floor is None else D(floor))
    assert (gate.below_floor, gate.required) == (below, required)


# ---------------------------------------------------------------- buyer responses


@pytest.mark.parametrize(
    ("decisions", "outcome"),
    [
        (["accepted"], ResponseOutcome.ACCEPTED),
        (["accepted", "accepted"], ResponseOutcome.ACCEPTED),
        (["rejected", "rejected"], ResponseOutcome.REJECTED),
        (["counter"], ResponseOutcome.COUNTERED),
        (["counter", "rejected"], ResponseOutcome.COUNTERED),
        (["counter", "accepted"], ResponseOutcome.MIXED),
        (["accepted", "rejected"], ResponseOutcome.MIXED),
    ],
)
def test_response_outcome(decisions: list[str], outcome: ResponseOutcome) -> None:
    assert response_outcome([ResponseDecision(d) for d in decisions]) is outcome


def test_response_line_validation() -> None:
    lid = uuid.uuid4()
    ResponseLineIn(line_id=lid, decision=ResponseDecision.COUNTER, counter_unit_price=D("1.1"))
    ResponseLineIn(line_id=lid, decision=ResponseDecision.COUNTER, counter_quantity=D("5"))
    with pytest.raises(ValidationError):
        ResponseLineIn(line_id=lid, decision=ResponseDecision.COUNTER)
    with pytest.raises(ValidationError):
        ResponseLineIn(line_id=lid, decision=ResponseDecision.REJECTED, counter_unit_price=D(1))
    with pytest.raises(ValidationError):
        ResponseLineIn(line_id=lid, decision=ResponseDecision.COUNTER, counter_quantity=D(0))


# ---------------------------------------------------------------- amendments


def _line(no: int, **kw: Any) -> dict[str, Any]:
    base = {
        "line_no": no,
        "product_id": "p",
        "description": "Acetone",
        "quantity": "10.0000",
        "unit": "KGM",
        "packing": None,
        "unit_price": "1.0000",
        "discount_pct": "0.0000",
        "unit_cost": "0.5000",
        "supplier_id": "s",
        "line_total": "10.00",
    }
    base.update(kw)
    return base


def test_line_diff_reports_fields_and_whole_lines() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    before = {a: _line(1), b: _line(2)}
    after = {a: _line(1, quantity="12.0000", line_total="12.00"), c: _line(3)}
    diff = _line_diff(before, after)
    assert diff["lines.1.quantity"] == {"from": "10.0000", "to": "12.0000"}
    assert diff["lines.1.line_total"] == {"from": "10.00", "to": "12.00"}
    assert diff["lines.2"]["to"] is None
    assert diff["lines.2"]["from"]["quantity"] == "10.0000"
    assert diff["lines.3"]["from"] is None
    assert "lines.1.unit" not in diff
    assert _line_diff(before, before) == {}


def test_redaction_drops_cost_fields_at_any_depth() -> None:
    data = {
        "order": {"total_amount": "1", "margin_pct": "5", "cost_total": "2"},
        "lines": [{"unit_price": "1", "unit_cost": "0.5", "supplier_id": "s"}],
        "lines.1.unit_cost": {"from": "1", "to": "2"},
        "lines.1.quantity": {"from": "1", "to": "2"},
    }
    assert _redact(data) == {
        "order": {"total_amount": "1"},
        "lines": [{"unit_price": "1"}],
        "lines.1.quantity": {"from": "1", "to": "2"},
    }


def test_amend_changes_validation() -> None:
    SalesOrderAmendChanges(notes="x")
    with pytest.raises(ValidationError):
        SalesOrderAmendChanges()
    with pytest.raises(ValidationError):
        SalesOrderAmendChanges(incoterm=None)
    with pytest.raises(ValidationError):
        SalesOrderAmendChanges.model_validate({"currency": "EUR"})
    with pytest.raises(ValidationError):
        SalesOrderAmendChanges(advance_pct=D(10), advance_amount=D(10))


def test_line_cancel_request() -> None:
    assert LineCancelRequest(reason="Short").qty is None
    with pytest.raises(ValidationError):
        LineCancelRequest(qty=D(0), reason="x")
    with pytest.raises(ValidationError):
        LineCancelRequest.model_validate({"qty": "1"})


# ---------------------------------------------------------------- fulfilment and requirements


def test_unit_conversion_is_exact_or_nothing() -> None:
    assert _in_unit(D("2"), "TNE", "KGM") == D("2000")
    assert _in_unit(D("5"), "KGM", "KGM") == D("5")
    assert _in_unit(D("5"), "KGM", "MTR") is None
    assert _in_unit(D("5"), "BOGUS", "KGM") is None


def _doc(code: str, status: str, day: int) -> DocumentFact:
    return DocumentFact(
        id=uuid.uuid4(),
        document_type_code=code,
        status=status,
        shipment_id=None,
        created_at=datetime(2026, 12, day, tzinfo=UTC),
    )


def test_document_status_takes_the_best_current_document() -> None:
    assert _document_status("CI", []) == ("missing", None)
    draft, approved = _doc("CI", "draft", 1), _doc("CI", "approved", 2)
    assert _document_status("CI", [draft]) == ("received", draft.id)
    assert _document_status("CI", [draft, approved, _doc("PL", "approved", 3)]) == (
        "approved",
        approved.id,
    )
    assert _document_status("CI", [_doc("CI", "rejected", 1)])[0] == "missing"


# ---------------------------------------------------------------- pipeline conversion


def test_pipeline_group_converts_each_currency_once() -> None:
    stats = [
        PipelineStat("draft", "USD", 2, D("100.005")),
        PipelineStat("draft", "INR", 1, D("50")),
        PipelineStat("draft", "EUR", 1, D("10")),
        PipelineStat("sent", "USD", 1, D("1")),
    ]
    rates = {"USD": FxRate("USD", "INR", date(2026, 12, 1), D("83.25"))}
    group = PipelineService._group(
        PipelineKind.QUOTATION, ("draft", "sent", "accepted"), stats, "INR", rates
    )
    draft, sent, accepted = group.stages
    assert draft.count == 4
    # USD 100.005 x 83.25 = 8325.416… → 8325.42; + INR 50.00; EUR left out.
    assert draft.value_base == D("8375.42")
    assert draft.unconverted == ["EUR"]
    assert sent.value_base == D("83.25")
    assert (accepted.count, accepted.value_base, accepted.totals) == (0, None, [])
    assert group.value_base == D("8458.67")
    assert group.count == 5
    assert group.unconverted == ["EUR"]


# ---------------------------------------------------------------- schemas and numbering


def test_costing_schema_refuses_floats_and_bad_rates() -> None:
    with pytest.raises(ValidationError):
        CostingRequest.model_validate(
            {"currency": "USD", "margin_pct": 10.5, "lines": [{"quantity": "1", "unit": "KGM"}]}
        )
    with pytest.raises(ValidationError):
        FxRateIn(base="USD", quote="USD", rate=D(1))
    with pytest.raises(ValidationError):
        CostElementIn.model_validate({"code": "teleport", "basis": "per_lot", "amount": "1"})
    req = CostingRequest.model_validate(
        {
            "currency": "usd",
            "lines": [{"quantity": "1", "unit": "kgm"}],
            "incentives": [{"code": " rodtep ", "rate_pct": "1"}],
            "margin_pct": "5",
        }
    )
    assert (req.currency, req.lines[0].unit, req.incentives[0].code) == ("USD", "KGM", "RODTEP")


def test_fx_rates_print_without_trailing_zeros() -> None:
    used = FxUsed(base="USD", quote="INR", rate=D("83.25000000"), source="given")  # type: ignore[arg-type]
    assert used.model_dump(mode="json")["rate"] == "83.25"
    used = FxUsed(base="USD", quote="INR", rate=D("100.00000000"), source="given")  # type: ignore[arg-type]
    assert used.model_dump(mode="json")["rate"] == "100"


def test_generate_request_takes_exactly_one_subject() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    GenerateRequest.model_validate({"type": "QUOTATION", "quotation_id": str(a)})
    GenerateRequest.model_validate({"type": "SUPPLIER_PO", "purchase_order_id": str(a)})
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({"type": "QUOTATION"})
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate(
            {"type": "QUOTATION", "quotation_id": str(a), "purchase_order_id": str(b)}
        )


def test_quotation_numbers_and_error_params() -> None:
    assert quotation_number("QT-26-0114", 1) == "QT-26-0114"
    assert quotation_number("QT-26-0114", 3) == "QT-26-0114-R3"
    assert _params({"code": "main_freight", "line": 2}) == {"element": "main_freight", "line": "2"}
