"""Beneficiary certificate and shipment advice templates, declarations in the view, enclosure
names (ADR 0124). Hermetic: sample data, no database."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import copy
from app.core.compose_constants import CORE_SHIPMENT_TYPES, ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose.agreement import extract_fields
from app.services.compose.context import (
    AdviceSnap,
    ComposeContext,
    DeclarationSnap,
    build_view,
    default_declarations,
)
from app.services.compose.loader import bill_snapshot, document_name, enclosure_list
from app.services.compose.matrix import document_values
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context, sample_master


def html_for(ctx: ComposeContext) -> str:
    return render(builtin(ctx.doc_type).source, build_view(ctx))


def test_every_core_document_has_a_builtin_that_renders_the_sample() -> None:
    for doc_type in CORE_SHIPMENT_TYPES:
        html = html_for(sample_context(doc_type))
        assert extract_fields(html)["doc.number"] == [f"{doc_type.value}-SAMPLE-0001"]


def test_certificate_prints_statements_with_their_clause_reference() -> None:
    html = html_for(sample_context(ComposeDocType.BC))
    assert "<h1>BENEFICIARY&#39;S CERTIFICATE</h1>" in html
    assert "WE HEREBY CERTIFY THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS" in html
    assert "As required by the documentary credit, field 46A 6" in html
    assert "We, the beneficiary of the documentary credit below" in html
    fields = extract_fields(html)
    assert fields["lc.number"] == ["SYNLC0001"]
    assert fields["seller.name"] == ["Synthetic Exports & Co. Pvt Ltd"]


def test_certificate_without_a_credit_names_the_buyer_and_the_seller() -> None:
    ctx = sample_context(ComposeDocType.BC)
    ctx = ctx.model_copy(update={"master": ctx.master.model_copy(update={"lc": None})})
    html = html_for(ctx)
    assert "We, the seller of the goods below, certify the following:" in html
    assert "Rhein &lt;Synthetic&gt; Chemie GmbH" in html  # the applicant block is the buyer


def test_certificate_template_survives_data_without_a_certificate() -> None:
    ctx = sample_context(ComposeDocType.BC)
    ctx = ctx.model_copy(update={"master": ctx.master.model_copy(update={"certificate": None})})
    assert "<h1>BENEFICIARY&#39;S CERTIFICATE</h1>" in html_for(ctx)


def test_advice_prints_transport_containers_value_and_the_credits_clause() -> None:
    html = html_for(sample_context(ComposeDocType.SHIPPING_ADVICE))
    fields = extract_fields(html)
    assert fields["transport.vessel"] == ["SYNTHETIC STAR"]
    assert fields["transport.bl_number"] == ["SYNBL0000001"]
    assert fields["transport.shipped_on_board_date"] == ["2026-12-10"]
    assert fields["containers.0.number"] == ["MSKU1234565"]
    assert fields["invoice.amount"] == ["22,450.00"]
    assert "COPY OF SHIPMENT ADVICE SENT TO APPLICANT WITHIN 3 DAYS" in html
    assert "insurance is yours to arrange" not in html
    values = document_values(
        {k: v[0] for k, v in fields.items()}, sample_context(ComposeDocType.CI).master.currency
    )
    assert values["transport.vessel"] == "SYNTHETIC STAR"
    assert values["transport.bl_number"] == "SYNBL0000001"


def test_advice_without_transport_document_or_clauses() -> None:
    ctx = sample_context(ComposeDocType.SHIPPING_ADVICE)
    advice = AdviceSnap(buyer_insures=True)
    ctx = ctx.model_copy(update={"master": ctx.master.model_copy(update={"advice": advice})})
    html = html_for(ctx)
    assert "transport.bl_number" not in extract_fields(html)
    assert "As required by the documentary credit" not in html
    assert "the cargo insurance is yours to arrange" in html


# ---------------------------------------------------------------- declarations in the view


def test_data_saved_before_declarations_prints_the_global_ones() -> None:
    ci = sample_context(ComposeDocType.CI)
    assert ci.master.declarations is None
    [only] = build_view(ci)["declarations"]
    assert only["code"] == "global.ci.true_and_correct"
    assert build_view(sample_context(ComposeDocType.PL))["declarations"] == []
    assert [d.code for d in default_declarations(ci)] == ["global.ci.true_and_correct"]


def test_stored_declarations_print_as_stored_or_translated() -> None:
    ci = sample_context(ComposeDocType.CI)
    master = ci.master.model_copy(
        update={
            "declarations": [
                DeclarationSnap(code="in.ci.x", text="STATUTORY WORDING"),
                DeclarationSnap(code="g", text="Fallback", label="declarations.no_such"),
            ]
        }
    )
    view = build_view(ci.model_copy(update={"master": master}))
    assert [d["text"] for d in view["declarations"]] == ["STATUTORY WORDING", "Fallback"]
    html = html_for(ci.model_copy(update={"master": master}))
    assert '<p class="declaration">STATUTORY WORDING</p>' in html
    assert "We declare that this invoice" not in html


# ---------------------------------------------------------------- wording built into the data


def test_bill_wording_comes_from_the_catalog() -> None:
    bill = bill_snapshot(sample_master(), "INV-9", "en")
    assert bill.tenor == "AT SIGHT"
    assert bill.drawn_under is not None
    assert bill.drawn_under.startswith("DRAWN UNDER DOCUMENTARY CREDIT NO. SYNLC0001 DATED")
    assert bill.payee == "OURSELVES"
    assert bill.instructions[-1] == "Please credit the proceeds to our account with you."


def test_enclosures_name_documents_and_send_the_advice_as_a_copy() -> None:
    docs = [
        SimpleNamespace(document_type_code=code, doc_number=f"N-{code}")
        for code in ("SHIPPING_ADVICE", "BC", "CI", "SWB", "SI")
    ]
    out = enclosure_list(docs)
    assert [e.type_code for e in out] == ["CI", "SWB", "BC", "SHIPPING_ADVICE"]
    advice = out[-1]
    assert (advice.name, advice.originals, advice.copies) == ("Shipment advice", 0, 1)
    assert out[1].name == "Sea waybill"


@pytest.mark.parametrize("code", sorted(catalog.labels("en")["document_types"]))
def test_catalog_document_names_agree_with_the_registry(code: str) -> None:
    if code in copy.DOCUMENT_TYPES:
        assert document_name(code) == copy.DOCUMENT_TYPES[code]
    assert document_name(code)


def test_unknown_document_types_print_their_registry_name_or_code() -> None:
    assert document_name("PHYTO") == "Phytosanitary certificate"
    assert document_name("ZZZ") == "ZZZ"
