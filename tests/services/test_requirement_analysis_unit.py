"""RequirementAnalysis pure parts: validators over the reader output, explicit "not stated",
gaps, catalogue exact matching, usual terms, blank-only filling (ADR 0051)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.ai.readers.base import UntrustedText
from app.ai.schemas.intake import RequirementExtraction
from app.core.intake_constants import RequirementAnalysisStatus
from app.core.order_constants import FieldStatus, IncotermCode, PaymentMethod, RequirementField
from app.models.intake import RequirementAnalysis
from app.repositories.intake import CatalogueItem
from app.services.requirement_analysis_service import (
    QUOTE_FIELDS,
    _fill_blanks,
    _manual_text,
    _most_common,
    exact_match,
    field_analysis,
    normalise,
    to_read,
    usual_days,
)
from tests.intake_fixtures import RFQ_TEXT, extraction, field

SOURCES = [UntrustedText(RFQ_TEXT, source="email")]


def run(**over: Any) -> Any:
    return normalise(RequirementExtraction.model_validate(extraction(**over)), SOURCES)


def test_stated_fields_are_normalised() -> None:
    n = run()
    assert n.product == "Acetone 99.5%"
    assert (n.quantity, n.unit) == (Decimal(20), "TNE")
    assert n.incoterm is IncotermCode.CIF
    assert n.incoterm_place == "Hamburg"
    assert (n.earliest, n.latest) == (date(2027, 1, 1), date(2027, 1, 31))
    assert n.payment_days == 60
    assert n.payment_method is PaymentMethod.OPEN_ACCOUNT
    assert n.documents == ["COA", "certificate of origin"]
    assert n.country == "DE"
    assert n.currency is None
    assert n.results["quantity"].evidence[0].found
    assert n.gaps == []


def test_not_stated_is_explicit_and_a_gap() -> None:
    n = run(packing=field("not_stated", confidence=0.7), incoterm=field("not_stated"))
    assert n.results["packing"].status == "not_stated"
    assert n.results["packing"].value is None
    assert n.results["packing"].evidence == []
    assert n.gaps == ["packing", "incoterm"]


def test_every_quote_field_missing_is_every_gap() -> None:
    n = run(
        **{
            k: field("not_stated")
            for k in (
                "product",
                "quantity",
                "packing",
                "incoterm",
                "delivery_window",
                "payment_terms",
                "destination",
            )
        },
        documents_requested=field("not_stated", items=[]),
    )
    assert n.gaps == list(QUOTE_FIELDS)


def test_low_confidence_is_a_gap() -> None:
    n = run(packing=field(value="drums", evidence="200 kg drums", confidence=0.3))
    assert n.gaps == ["packing"]


def test_unverified_evidence_halves_confidence_and_is_flagged() -> None:
    n = run(packing=field(value="bags", evidence="in 50 kg bags", confidence=0.9))
    r = n.results["packing"]
    assert r.confidence == Decimal("0.45")
    assert r.issues == ["evidence_not_found"]
    assert "packing" in n.gaps


def test_ambiguous_unit_does_not_fill_the_quantity() -> None:
    n = run(quantity=field(amount="20", unit="tons", evidence="20 MT"))
    assert n.quantity is None
    assert "unit_unclear" in n.results["quantity"].issues
    assert "quantity" in n.gaps


def test_bad_window_and_unknown_codes_are_rejected() -> None:
    n = run(
        delivery_window=field(
            earliest="2027-02-01", latest="2027-01-01", evidence="shipment January"
        ),
        destination=field(country="XX", place="Atlantis", evidence="CIF Hamburg"),
        currency=field(code="ABC", evidence="CIF Hamburg"),
    )
    assert n.earliest is None
    assert "window_order" in n.results["delivery_window"].issues
    assert n.country is None
    assert "country_unknown" in n.results["destination"].issues
    assert n.currency is None
    assert n.results["currency"].issues == ["currency_unknown"]


def test_field_analysis_carries_evidence_and_source() -> None:
    message_id = uuid.uuid4()
    out = field_analysis(run(), message_id)
    qty = out[RequirementField.QUANTITY]
    assert qty.status is FieldStatus.STATED
    assert qty.evidence[0].ref_id == message_id
    assert qty.evidence[0].quote == "20 MT"
    assert out[RequirementField.CURRENCY].status is FieldStatus.NOT_STATED
    manual = field_analysis(run(), None)
    assert manual[RequirementField.QUANTITY].evidence[0].source.value == "manual"


def item(sku: str, name: str) -> CatalogueItem:
    return CatalogueItem(uuid.uuid4(), sku, name, None, "KGM", "chemicals", None, None, None, {}, 1)


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("Acetone 99.5% min", "ACE-995"),
        ("need ace-995 urgently", "ACE-995"),
        ("Cumin seeds Singapore quality", "CUM-1"),
        ("Toluene", None),
        ("", None),
    ],
)
def test_exact_match(requested: str, expected: str | None) -> None:
    catalogue = [
        item("ACE-995", "Acetone 99.5%"),
        item("CUM-1", "Cumin seeds"),
        item("CUM-2", "Cumin"),
    ]
    found = exact_match(requested, catalogue)
    assert (found.sku if found else None) == expected


def test_usual_days_prefers_master_data_then_history() -> None:
    party = cast(Any, SimpleNamespace(payment_terms_days=45))
    assert usual_days(party, [60, 60]) == 45
    assert usual_days(None, [30, 60, 60]) == 60
    assert usual_days(None, []) is None
    assert _most_common(["CIF", None, "FOB", "CIF"]) == "CIF"
    assert _most_common([None]) is None


def requirement(**over: Any) -> Any:
    base = dict(
        incoterm=None,
        incoterm_place=None,
        payment_terms=None,
        delivery_from=None,
        delivery_to=None,
        documents_requested=[],
        destination_country=None,
        destination_port=None,
        currency=None,
        notes=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def line(**over: Any) -> Any:
    base = dict(
        description="Acetone",
        product_id=None,
        grade=None,
        specs=None,
        quantity=Decimal(5),
        unit="TNE",
        packing=None,
        target_price=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_fill_blanks_fills_empty_requirement_and_creates_a_line() -> None:
    pid = uuid.uuid4()
    update = _fill_blanks(requirement(), [], run(), pid, uuid.uuid4())
    assert update.incoterm is IncotermCode.CIF
    assert update.destination_country == "DE"
    assert update.payment_terms == "60 days from BL"
    assert update.lines is not None
    assert update.lines[0].product_id == pid
    assert update.lines[0].quantity == Decimal(20)
    assert update.lines[0].unit == "TNE"
    assert RequirementField.QUANTITY in update.lines[0].analysis


def test_fill_blanks_never_overwrites_a_persons_values() -> None:
    req = requirement(incoterm="FOB", payment_terms="advance", destination_country="FR")
    update = _fill_blanks(req, [line()], run(), None, None)
    fields = update.model_fields_set
    assert "incoterm" not in fields
    assert "payment_terms" not in fields
    assert "destination_country" not in fields
    assert update.lines is None


def test_fill_blanks_sets_the_matched_product_on_a_single_line() -> None:
    pid = uuid.uuid4()
    update = _fill_blanks(requirement(), [line()], run(), pid, None)
    assert update.lines is not None
    assert update.lines[0].product_id == pid
    assert update.lines[0].quantity == Decimal(5)  # the person's quantity stays


def test_locode_place_fills_the_port() -> None:
    n = run(destination=field(country="DE", place="DEHAM", evidence="CIF Hamburg"))
    assert _fill_blanks(requirement(), [], n, None, None).destination_port == "DEHAM"


def test_manual_text_joins_notes_and_lines() -> None:
    text = _manual_text(
        cast(Any, requirement(notes="Buyer called")),
        [line(grade="99.5%", packing="drums")],
    )
    assert "Buyer called" in text
    assert "Acetone 99.5%" in text
    assert "5 TNE" in text


def test_to_read_round_trips_a_row() -> None:
    row = RequirementAnalysis(
        requirement_id=uuid.uuid4(),
        status=RequirementAnalysisStatus.COMPLETED.value,
        runs=2,
        analysed_at=datetime(2026, 12, 1, tzinfo=UTC),
        fields={k: v.model_dump(mode="json") for k, v in run().results.items()},
        gaps=["packing"],
        product_matches=[],
        required_documents=[],
        compliance_notes=[],
        credit=None,
        term_deviations=[],
        notes=[],
    )
    read = to_read(row)
    assert read.gap_labels == ["the packing you prefer"]
    assert read.fields["quantity"].value == "20 MT"
    assert read.runs == 2
