"""Customs invoice and shipper's letter of instruction: the built-ins, numbering, labels and the
view keys they print (#646, ADR 0710). Hermetic."""

from __future__ import annotations

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.numbering import DEFAULT_SERIES
from app.services.compose import labels as catalog
from app.services.compose.context import build_view, freight_payable_by
from app.services.compose.rendering import _NAMES, builtin, render
from app.services.compose.sample import sample_context
from app.services.compose_service import SERIES

NEW = (ComposeDocType.CUSTOMS_INV, ComposeDocType.SLI)


def _html(doc_type: ComposeDocType, **update: object) -> str:
    ctx = sample_context(doc_type)
    if update:
        ctx = ctx.model_copy(update={"master": ctx.master.model_copy(update=update)})
    return render(builtin(doc_type).source, build_view(ctx))


@pytest.mark.parametrize("doc_type", NEW)
def test_both_types_have_a_builtin_series_and_name(doc_type: ComposeDocType) -> None:
    template = builtin(doc_type)
    assert template.locale == "en"
    assert template.variant == "standard"
    assert template.name == _NAMES[doc_type]
    assert SERIES[doc_type] in DEFAULT_SERIES
    assert catalog.labels("en")["document_types"][doc_type.value] == _NAMES[doc_type]
    html = _html(doc_type)
    assert "<html" in html
    assert "{{" not in html


def test_series_formats() -> None:
    assert DEFAULT_SERIES["customs_invoice"][0] == "CUI/{fy}/{seq:4}"
    assert DEFAULT_SERIES["shipper_letter_of_instruction"][0] == "SLI/{fy}/{seq:4}"


def test_customs_invoice_prints_lines_charges_and_reference() -> None:
    html = _html(ComposeDocType.CUSTOMS_INV)
    for text in ("Acetone 99.5%", "291411", "India", "20,000.00", "Toluene", "290230"):
        assert text in html
    assert "Freight USD" in html
    assert "1,200.00" in html
    assert "Insurance USD" in html
    assert "286.54" in html
    assert "23,936.54" in html
    assert "INV/26-27/0001" in html
    assert "Exporter&#39;s declaration" in html or "Exporter's declaration" in html


def test_customs_invoice_without_charges_or_invoice_has_no_such_rows() -> None:
    html = _html(ComposeDocType.CUSTOMS_INV, totals=None, invoice_number=None, invoice_date=None)
    assert "Freight" not in html
    assert "Insurance" not in html
    assert "Commercial invoice no." not in html


def test_sli_prints_parties_routing_and_who_pays_freight() -> None:
    html = _html(ComposeDocType.SLI)
    assert "BlueWave Synthetic Logistics" in html
    assert "INNSA" in html
    assert "DEHAM" in html
    assert "CIF" in html
    assert "Shipper (prepaid)" in html
    assert "RSC/HAM/1-100" in html


def test_sli_fob_is_payable_by_the_consignee() -> None:
    html = _html(ComposeDocType.SLI, incoterm="FOB")
    assert "Consignee (collect)" in html


@pytest.mark.parametrize(
    ("incoterm", "expected"),
    [
        ("CIF", "shipper"),
        ("DAP", "shipper"),
        ("FOB", "consignee"),
        ("EXW", "consignee"),
        (None, ""),
    ],
)
def test_freight_payable_by(incoterm: str | None, expected: str) -> None:
    assert freight_payable_by(incoterm) == expected


@pytest.mark.parametrize("doc_type", NEW)
def test_view_keys_are_always_present(doc_type: ComposeDocType) -> None:
    view = build_view(sample_context(doc_type))
    assert set(view["charges"]) == {"freight", "insurance", "other", "discount"}
    assert view["documents_requested"] == []
    assert view["freight_payable_by"] == "shipper"
    if doc_type is ComposeDocType.CUSTOMS_INV:
        assert view["charges"]["freight"] == "1,200.00"
        assert view["addressee"] is None
    else:
        assert view["charges"] == {"freight": "", "insurance": "", "other": "", "discount": ""}
        assert view["addressee"]["name"] == "BlueWave Synthetic Logistics"


def test_other_languages_print_english_labels() -> None:
    ctx = sample_context(ComposeDocType.SLI)
    html = render(builtin(ComposeDocType.SLI).source, build_view(ctx, language="xx"), language="xx")
    assert "SHIPPER" in html
