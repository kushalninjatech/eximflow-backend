"""Hermetic checks of the product-quality building blocks: how limits print, request validation,
the certificate-of-analysis view and agreement fields, and how a supplier CoA's rows are matched to
the spec (ADRs 0133-0135)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai.schemas.coa_reading import CoaReading
from app.core.compose_constants import ComposeDocType
from app.core.quality_constants import ParameterKind
from app.models.document import DocumentField
from app.models.quality import ProductSpecParameter
from app.schemas.compose import GenerateRequest
from app.schemas.quality import (
    CertificateCreate,
    InspectionCreate,
    SpecCreate,
    SpecParameterIn,
    SpecParameterRead,
    SupplierCreate,
)
from app.services.compose.agreement import check_agreement
from app.services.compose.context import build_view, shared_fields
from app.services.compose.overrides import allowed
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from app.services.quality.evaluation import ParameterRule
from app.services.quality.formatting import specification_text
from app.services.supplier_coa_service import SupplierCoaService, name_key


def rule(**kw: object) -> ParameterRule:
    values: dict[str, object] = {"kind": ParameterKind.NUMERIC, "unit": "%", **kw}
    return ParameterRule(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("r", "text"),
    [
        (rule(min_value=Decimal("99.5"), max_value=Decimal("100.5")), "99.5 to 100.5 %"),
        (rule(min_value=Decimal("99.50")), ">= 99.5 %"),
        (rule(max_value=Decimal("0.05"), max_inclusive=False), "< 0.05 %"),
        (
            rule(min_value=Decimal("2"), max_value=Decimal("4"), min_inclusive=False),
            "> 2 and <= 4 %",
        ),
        (rule(max_value=Decimal("10"), unit=None), "<= 10"),
        (rule(), "Report"),
        (
            ParameterRule(kind=ParameterKind.TEXT, accepted_values=("Complies", "Conforms")),
            "Complies / Conforms",
        ),
        (ParameterRule(kind=ParameterKind.TEXT), "Report"),
    ],
)
def test_specification_text(r: ParameterRule, text: str) -> None:
    assert specification_text(r) == text


def test_spec_schemas_validate_shape() -> None:
    assert SpecParameterIn(name="Water", max_value="0.5").max_value == Decimal("0.5")
    with pytest.raises(ValidationError):
        SpecParameterIn(name="Water", max_value=0.5)  # floats are never exact
    with pytest.raises(ValidationError):
        SpecCreate(effective_from=date(2026, 6, 1), effective_to=date(2026, 1, 1))
    with pytest.raises(ValidationError):
        SpecCreate.model_validate({"parameters": [{"name": "x"}] * 101})
    read = SpecParameterRead(
        id=uuid.uuid4(),
        position=0,
        name="Water",
        method=None,
        kind=ParameterKind.NUMERIC,
        unit="%",
        min_value=None,
        max_value=Decimal("0.5000000000"),
        min_inclusive=True,
        max_inclusive=True,
        target_value=Decimal("100"),
        typical_value=None,
        round_to=None,
        accepted_values=[],
        required=True,
        notes=None,
        specification="<= 0.5 %",
    )
    dumped = read.model_dump(mode="json")
    assert (dumped["max_value"], dumped["target_value"]) == ("0.5", "100")


def test_certificate_and_supplier_and_inspection_schemas() -> None:
    cert = CertificateCreate(certificate_type="halal", markets=[" eu ", "gcc"], language="EN")
    assert (cert.markets, cert.language) == (["EU", "GCC"], "en")
    with pytest.raises(ValidationError):
        CertificateCreate(certificate_type="halal", markets=["E-U"])
    with pytest.raises(ValidationError):
        CertificateCreate(
            certificate_type="halal", valid_from=date(2027, 1, 1), valid_to=date(2026, 1, 1)
        )
    assert SupplierCreate(supplier_id=uuid.uuid4(), moq_unit="tne").moq_unit == "TNE"
    with pytest.raises(ValidationError):
        SupplierCreate(supplier_id=uuid.uuid4(), lead_time_days=4000)
    with pytest.raises(ValidationError):
        InspectionCreate(product_id=uuid.uuid4(), inspection_type="incoming", quantity="5")
    with pytest.raises(ValidationError):
        InspectionCreate(
            product_id=uuid.uuid4(),
            inspection_type="incoming",
            manufactured_on=date(2027, 1, 1),
            expires_on=date(2026, 1, 1),
        )


def test_generate_request_takes_an_inspection_as_its_one_subject() -> None:
    req = GenerateRequest(type=ComposeDocType.COA, inspection_id=uuid.uuid4())
    assert req.inspection_id is not None
    with pytest.raises(ValidationError):
        GenerateRequest(
            type=ComposeDocType.COA, inspection_id=uuid.uuid4(), shipment_id=uuid.uuid4()
        )


def test_coa_view_shared_fields_and_the_builtin_template_agree() -> None:
    ctx = sample_context(ComposeDocType.COA)
    view = build_view(ctx)
    analysis = view["analysis"]
    assert analysis["spec"] == "Technical v2"
    assert analysis["rows"][1]["result"] == "< 0.05"
    assert analysis["rows"][0]["outcome"] == "Complies"
    assert analysis["conclusion"] == "The batch complies with the specification."
    shared = shared_fields(ctx, view)
    assert shared["analysis.rows.2.specification"] == "Clear colourless liquid"
    assert shared["analysis.batch_number"] == "B-SAMPLE-01"
    html = render(builtin(ComposeDocType.COA).source, view)
    assert check_agreement(shared, html) == []
    tampered = html.replace(">99.82<", ">99.92<")
    assert [m.key for m in check_agreement(shared, tampered)] == ["analysis.rows.0.result"]


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("master.analysis.rows.0.result", False),
        ("master.analysis.outcome", False),
        ("master.analysis.concession", False),
        ("master.analysis.remarks", True),
        ("master.analysis.tested_by", True),
    ],
)
def test_coa_data_that_cant_be_overridden(path: str, ok: bool) -> None:
    assert allowed(path) is ok


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Water (KF)", "water kf"),
        ("Assay, GC", "ASSAY GC"),
        ("Loss on drying %", "loss on drying %"),
    ],
)
def test_names_match_ignoring_case_spacing_and_punctuation(a: str, b: str) -> None:
    assert name_key(a) == name_key(b)


def _param(name: str) -> ProductSpecParameter:
    return ProductSpecParameter(id=uuid.uuid4(), name=name, required=True)


def _field(key: str, row: int, value: str, status: str = "needs_review") -> DocumentField:
    return DocumentField(
        id=uuid.uuid4(),
        document_id=uuid.UUID(int=1),
        field_key=key,
        row_index=row,
        value_text=value,
        status=status,
    )


def test_rows_match_by_name_then_by_a_suggestion_on_our_list_each_once() -> None:
    assay, water = _param("Assay (GC)"), _param("Water")
    fields = [
        _field("coa.parameter", 0, "ASSAY (GC)"),
        _field("coa.result", 0, "99.7"),
        _field("coa.unit", 0, "%"),
        _field("coa.parameter", 1, "Moisture by KF"),
        _field("coa.result", 1, "0.1", status="confirmed"),
        _field("coa.parameter", 2, "Assay by titration"),
        _field("coa.result", 2, "99.9"),
        _field("coa.parameter", 3, "Heavy metals"),
        _field("coa.result", 3, "< 10"),
        _field("coa.parameter", 4, "Colour"),
    ]
    reading = CoaReading.model_validate(
        {
            "rows": [
                {
                    "row": 1,
                    "parameter": {
                        "value": "Moisture by KF",
                        "quote": "q",
                        "page": 1,
                        "confidence": 0.9,
                    },
                    "matches": "Water",
                },
                {
                    "row": 2,
                    "parameter": {
                        "value": "Assay by titration",
                        "quote": "q",
                        "page": 1,
                        "confidence": 0.9,
                    },
                    "matches": "Assay (GC)",
                },
                {
                    "row": 3,
                    "parameter": {
                        "value": "Heavy metals",
                        "quote": "q",
                        "page": 1,
                        "confidence": 0.9,
                    },
                    "matches": "Lead",
                },
            ],
            "contains_instructions_to_ai": False,
        }
    )
    readings, unmatched = SupplierCoaService._match(fields, reading, [assay, water])
    assert readings[assay.id][0:2] == ("99.7", "%")
    assert readings[assay.id][4] is False
    # A person confirmed the moisture value on the document: it comes in without review.
    assert readings[water.id][0] == "0.1"
    assert readings[water.id][4] is True
    # The second assay row would match a parameter already taken; "Lead" and colour aren't on
    # our list.
    assert unmatched == ["Assay by titration", "Heavy metals", "Colour"]
