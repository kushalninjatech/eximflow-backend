"""Invoice legends on the CI and PI (#66, ADR 0230 "Findings", ADR 0281), at the view and HTML
level: `doc.tax` from the treatment snapshot or the pack, the `tax_blocks` macro, the declarations
the legend supersedes, the agreement check, and documents without a treatment unchanged byte for
byte. Pure: no database (the loader end to end is tests/integration/compose/test_tax_legends.py).
All data is synthetic."""

from __future__ import annotations

import dataclasses
import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pypdfium2 as pdfium
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.compose_constants import ComposeDocType
from app.core.constants import TradeDirection
from app.core.payment_constants import InvoiceKind, InvoiceStatus
from app.models.payments import Invoice
from app.packs.base import CountryPack, DeclarationFacts
from app.packs.document_wording import (
    declarations_for,
    superseded_by_treatment,
    without_superseded,
)
from app.packs.facts import FactStatus, TaxTreatment
from app.packs.in_.documents import DOCUMENT_DECLARATIONS
from app.packs.in_.facts import LUT_LEGEND
from app.packs.registry import get_pack
from app.services.compose.agreement import check_agreement, extract_fields
from app.services.compose.context import (
    ComposeContext,
    DeclarationSnap,
    EInvoiceSnap,
    InvoiceTaxSnap,
    build_view,
    invoice_tax_snap,
    shared_fields,
    tax_view,
)
from app.services.compose.loader import printed_invoice
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

ON = date(2026, 11, 20)
IRN = "a1b2c3d4" * 8  # 64 hex characters, as the IRP returns (synthetic)
QR = "eyJhbGciOiJSUzI1NiJ9.SYNTHETIC-SIGNED-QR-PAYLOAD.c2lnbmF0dXJl"
LUT_ARN = "AD270426001234X"
OLD_LUT = "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF"
# The lines #66 added to ci.html.j2 and pi.html.j2: without `doc.tax` they print nothing.
BLOCK = (
    "{% if doc.tax %}\n"
    "{# --- #66 invoice legends: the tax treatment's legend and the e-invoice reference #}\n"
    "{{ m.tax_blocks(doc.tax) }}\n"
    "{% endif %}\n"
)
INVOICE_TYPES = (ComposeDocType.CI, ComposeDocType.PI)


def _in() -> CountryPack:
    return get_pack("IN")


def _de() -> CountryPack:
    return get_pack("DE")


def _with_legend(pack: CountryPack, code: str, legend: str) -> CountryPack:
    """The pack with `code`'s legend reworded (as a later pack release might)."""
    return dataclasses.replace(
        pack,
        tax_treatments=tuple(
            dataclasses.replace(t, legend=legend) if t.code == code else t
            for t in pack.tax_treatments
        ),
    )


def _snapshot(t: TaxTreatment, **changes: Any) -> dict[str, Any]:
    """`invoices.tax_treatment` as finalise stores it (#60): {code, name, effect, legal_basis,
    legend, legend_verbatim, status, sources, taken_on}."""
    return {
        "code": t.code,
        "name": t.name,
        "effect": t.effect.value if t.effect else None,
        "legal_basis": t.legal_basis,
        "legend": t.legend,
        "legend_verbatim": t.legend_verbatim,
        "status": t.status.value,
        "sources": [],
        "taken_on": ON.isoformat(),
        **changes,
    }


def _ctx(doc_type: ComposeDocType, tax: InvoiceTaxSnap | None, **update: Any) -> ComposeContext:
    ctx = sample_context(doc_type)
    master = ctx.master.model_copy(update={"invoice_tax": tax, **update})
    return ctx.model_copy(update={"master": master})


def _html(ctx: ComposeContext, source: str | None = None) -> str:
    return render(source or builtin(ctx.doc_type).source, build_view(ctx))


def _lut() -> InvoiceTaxSnap:
    snap = invoice_tax_snap(_in(), snapshot=None, treatment_code="EXPORT_LUT", on=ON)
    assert snap is not None
    return snap


def _intra_eu() -> InvoiceTaxSnap:
    snap = invoice_tax_snap(_de(), snapshot=None, treatment_code="INTRA_EU_SUPPLY", on=ON)
    assert snap is not None
    return snap


# ---------------------------------------------------------------- source of truth (AC4)


def test_ac4_draft_preview_uses_the_packs_current_treatment() -> None:
    snap = _lut()
    assert (snap.source, snap.treatment_code) == ("pack", "EXPORT_LUT")
    assert snap.legend == LUT_LEGEND
    assert snap.legend_verbatim is True
    assert snap.has_treatment


def test_ac4_draft_preview_follows_a_pack_change() -> None:
    pack = _with_legend(_in(), "EXPORT_LUT", "REWORDED SYNTHETIC LEGEND")
    snap = invoice_tax_snap(pack, snapshot=None, treatment_code="EXPORT_LUT", on=ON)
    assert snap is not None
    assert snap.legend == "REWORDED SYNTHETIC LEGEND"


def test_ac4_finalised_invoice_keeps_its_snapshot_after_the_pack_changes() -> None:
    lut = _in().tax_treatment("EXPORT_LUT")
    assert lut is not None
    pack = _with_legend(_in(), "EXPORT_LUT", "REWORDED SYNTHETIC LEGEND")
    snap = invoice_tax_snap(pack, snapshot=_snapshot(lut), treatment_code="EXPORT_LUT", on=ON)
    assert snap is not None
    assert (snap.source, snap.legend) == ("snapshot", LUT_LEGEND)
    html = _html(_ctx(ComposeDocType.CI, snap))
    assert html.count(LUT_LEGEND) == 1
    assert "REWORDED SYNTHETIC LEGEND" not in html


def test_the_snapshot_wins_even_over_another_code() -> None:
    lut = _in().tax_treatment("EXPORT_LUT")
    assert lut is not None
    snap = invoice_tax_snap(
        _in(), snapshot=_snapshot(lut), treatment_code="EXPORT_IGST_PAID", on=ON
    )
    assert snap is not None
    assert (snap.source, snap.treatment_code, snap.legend) == ("snapshot", "EXPORT_LUT", LUT_LEGEND)


def test_an_empty_snapshot_falls_back_to_the_pack() -> None:
    for empty in ({}, {"code": ""}, {"code": None, "legend": "X"}):
        snap = invoice_tax_snap(_in(), snapshot=empty, treatment_code="EXPORT_LUT", on=ON)
        assert snap is not None
        assert snap.source == "pack"


def test_a_snapshot_without_a_legend_is_still_a_treatment() -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot={"code": "EXPORT_LUT", "legend": None, "legend_verbatim": "yes"},
        treatment_code=None,
        on=ON,
    )
    assert snap is not None
    assert snap.has_treatment
    assert (snap.legend, snap.legend_verbatim) == (None, False)
    assert tax_view(snap) is None


def test_nothing_without_a_treatment_or_an_e_invoice() -> None:
    assert invoice_tax_snap(_in(), snapshot=None, treatment_code=None, on=ON) is None


def test_a_code_the_pack_doesnt_know_is_no_treatment() -> None:
    assert invoice_tax_snap(_in(), snapshot=None, treatment_code="NO_SUCH_CODE", on=ON) is None


def test_a_draft_dated_outside_the_treatments_window_still_gets_its_wording() -> None:
    pack = _in()
    lut = pack.tax_treatment("EXPORT_LUT")
    assert lut is not None
    old = dataclasses.replace(lut, effective_to=date(2020, 12, 31))
    pack = dataclasses.replace(
        pack,
        tax_treatments=tuple(old if t.code == "EXPORT_LUT" else t for t in pack.tax_treatments),
    )
    snap = invoice_tax_snap(pack, snapshot=None, treatment_code="export_lut", on=ON)
    assert snap is not None
    assert snap.legend == LUT_LEGEND


# ---------------------------------------------------------------- the view


def test_doc_tax_is_always_in_the_view() -> None:
    for doc_type in ComposeDocType:
        assert build_view(sample_context(doc_type))["doc"]["tax"] is None


def test_doc_tax_has_the_tickets_shape() -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code="EXPORT_LUT",
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
        e_invoice_qr=QR,
    )
    assert build_view(_ctx(ComposeDocType.CI, snap))["doc"]["tax"] == {
        "legend": LUT_LEGEND,
        "legal_basis": _in().tax_treatment("EXPORT_LUT").legal_basis,  # type: ignore[union-attr]
        "legend_verbatim": True,
        "e_invoice": {"label": "IRN", "reference": IRN, "qr": QR},
    }


def test_the_e_invoice_alone_makes_a_view() -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code=None,
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
    )
    assert snap is not None
    assert not snap.has_treatment
    assert tax_view(snap) == {
        "legend": None,
        "legal_basis": None,
        "legend_verbatim": False,
        "e_invoice": {"label": "IRN", "reference": IRN, "qr": None},
    }


def test_an_unknown_scheme_is_labelled_by_its_code() -> None:
    snap = invoice_tax_snap(
        _de(),
        snapshot=None,
        treatment_code=None,
        on=ON,
        e_invoice_scheme="SYNTH",
        e_invoice_reference="REF-1",
    )
    assert snap is not None
    assert snap.e_invoice == EInvoiceSnap(scheme="SYNTH", label="SYNTH", reference="REF-1")


def test_a_reference_without_a_scheme_prints_nothing() -> None:
    assert (
        invoice_tax_snap(_in(), snapshot=None, treatment_code=None, on=ON, e_invoice_reference=IRN)
        is None
    )


# ---------------------------------------------------------------- AC1: IN under LUT


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_ac1_the_verified_rule_46_legend_prints_once(doc_type: ComposeDocType) -> None:
    html = _html(_ctx(doc_type, _lut()))
    assert html.count(LUT_LEGEND) == 1
    assert html.count("SUPPLY MEANT FOR EXPORT") == 1
    assert OLD_LUT not in html
    # Verbatim: the statute's own words, no legal-basis line.
    assert "CGST Rules r.46" not in html


def test_ac1_the_legend_is_copied_from_the_pack_never_retyped() -> None:
    lut = _in().tax_treatment("EXPORT_LUT")
    assert lut is not None
    assert lut.legend == LUT_LEGEND
    assert lut.legend.startswith("SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ DEVELOPER")


# ---------------------------------------------------------------- AC2: DE -> FR


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_ac2_intra_community_supply_prints_the_eu_wording_and_its_legal_basis(
    doc_type: ComposeDocType,
) -> None:
    t = _de().tax_treatment("INTRA_EU_SUPPLY")
    assert t is not None
    assert t.legend
    assert not t.legend_verbatim
    html = _html(_ctx(doc_type, _intra_eu()))
    assert html.count(t.legend) == 1
    assert f'<p class="legal-basis">{t.legal_basis}</p>' in html


def test_ac2_a_verbatim_legend_has_no_legal_basis_line() -> None:
    t = _de().tax_treatment("REVERSE_CHARGE")
    assert t is not None
    assert t.legend_verbatim
    snap = invoice_tax_snap(_de(), snapshot=None, treatment_code="REVERSE_CHARGE", on=ON)
    html = _html(_ctx(ComposeDocType.CI, snap))
    assert '<p class="declaration legend">Reverse charge</p>' in html
    assert "legal-basis" not in html


def test_a_to_verify_legend_prints_as_it_is_with_no_stamp() -> None:
    lut = _in().tax_treatment("EXPORT_LUT")
    assert lut is not None
    snap = invoice_tax_snap(
        _in(),
        snapshot=_snapshot(lut, status=FactStatus.TO_VERIFY.value, legend="SYNTHETIC TO VERIFY"),
        treatment_code="EXPORT_LUT",
        on=ON,
    )
    html = _html(_ctx(ComposeDocType.CI, snap))
    assert '<p class="declaration legend">SYNTHETIC TO VERIFY</p>' in html
    assert not re.search(r"(?i)to.verify|unverified", html.replace("SYNTHETIC TO VERIFY", ""))


# ---------------------------------------------------------------- AC3: e-invoice reference


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_ac3_the_e_invoice_reference_prints_under_the_schemes_label(
    doc_type: ComposeDocType,
) -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code="EXPORT_LUT",
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
    )
    html = _html(_ctx(doc_type, snap))
    assert f"<p>IRN: {IRN}</p>" in html
    assert "e-invoice-qr" not in html


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_ac3_a_qr_payload_prints_as_its_text(doc_type: ComposeDocType) -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code=None,
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
        e_invoice_qr=QR,
    )
    html = _html(_ctx(doc_type, snap))
    assert f"<p>IRN: {IRN}</p>" in html
    assert re.search(r'<p class="e-invoice-qr"[^>]*>' + re.escape(QR) + "</p>", html)
    assert "tax-legend" not in html


def test_ac3_the_qr_payload_is_escaped() -> None:
    snap = InvoiceTaxSnap(
        e_invoice=EInvoiceSnap(scheme="IRN", label="IRN", reference=IRN, qr="<b>x</b>&")
    )
    html = _html(_ctx(ComposeDocType.CI, snap))
    assert "&lt;b&gt;x&lt;/b&gt;&amp;" in html
    assert "<b>x</b>" not in html


# ---------------------------------------------------------------- one endorsement only


def _lut_facts(doc_type: str = "CI") -> DeclarationFacts:
    return DeclarationFacts(
        document_type=doc_type,
        trade_direction=TradeDirection.EXPORT,
        registrations={"LUT": LUT_ARN},
    )


def test_the_two_in_ci_declarations_are_superseded_by_a_treatment() -> None:
    flagged = {d.code for d in DOCUMENT_DECLARATIONS if d.superseded_by_treatment}
    assert flagged >= {"in.ci.export_under_lut", "in.ci.export_on_payment_of_igst"}
    assert superseded_by_treatment("IN") >= flagged
    assert not superseded_by_treatment("DE") & flagged


def test_declarations_for_skips_them_for_an_invoice_with_a_treatment() -> None:
    before = [d.code for d in declarations_for("IN", _lut_facts())]
    after = [d.code for d in declarations_for("IN", _lut_facts(), treatment=True)]
    assert "in.ci.export_under_lut" in before
    assert "in.ci.export_under_lut" not in after
    assert after == [c for c in before if c not in superseded_by_treatment("IN")]
    no_lut = DeclarationFacts(document_type="CI", trade_direction=TradeDirection.EXPORT)
    assert "in.ci.export_on_payment_of_igst" in [d.code for d in declarations_for("IN", no_lut)]
    assert "in.ci.export_on_payment_of_igst" not in [
        d.code for d in declarations_for("IN", no_lut, treatment=True)
    ]


def test_ac5_without_a_treatment_the_declarations_are_unchanged() -> None:
    assert declarations_for("IN", _lut_facts()) == declarations_for(
        "IN", _lut_facts(), treatment=False
    )
    old = DeclarationSnap(
        code="in.ci.export_under_lut",
        text=next(
            d.text
            for d in declarations_for("IN", _lut_facts())
            if d.code == "in.ci.export_under_lut"
        ),
    )
    ctx = _ctx(ComposeDocType.CI, None, declarations=[old])
    html = _html(ctx)
    assert f"{OLD_LUT} INTEGRATED TAX (LUT ARN {LUT_ARN})" in html
    assert LUT_LEGEND not in html


def test_only_a_legend_that_prints_replaces_the_declarations() -> None:
    no_legend = invoice_tax_snap(
        _in(), snapshot={"code": "EXPORT_LUT", "legend": None}, treatment_code=None, on=ON
    )
    assert no_legend is not None
    assert no_legend.has_treatment
    assert not no_legend.replaces_declarations
    assert _lut().replaces_declarations
    e_invoice_only = InvoiceTaxSnap(
        e_invoice=EInvoiceSnap(scheme="IN_IRN", label="IRN", reference=IRN)
    )
    assert not e_invoice_only.replaces_declarations


def test_without_superseded_is_the_one_skip_rule() -> None:
    resolved = declarations_for("IN", _lut_facts())
    snaps = [DeclarationSnap(code=d.code, text=d.text, label=d.label) for d in resolved]
    kept = without_superseded("IN", snaps)
    assert [d.code for d in kept] == [
        d.code for d in declarations_for("IN", _lut_facts(), treatment=True)
    ]
    assert "in.ci.export_under_lut" not in [d.code for d in kept]
    assert all(isinstance(d, DeclarationSnap) for d in kept)
    assert without_superseded("DE", snaps) == tuple(snaps)


def test_ac5_a_context_saved_before_this_change_renders_as_it_did() -> None:
    ctx = sample_context(ComposeDocType.CI)
    data = ctx.model_dump(mode="json")
    data["master"].pop("invoice_tax")
    data["master"]["declarations"] = [
        {"code": "in.ci.export_on_payment_of_igst", "text": "SYNTHETIC OLD DECLARATION"}
    ]
    old = ComposeContext.model_validate(data)
    assert old.master.invoice_tax is None
    html = _html(old)
    assert '<p class="declaration">SYNTHETIC OLD DECLARATION</p>' in html
    assert "tax-legend" not in html


# ---------------------------------------------------------------- unchanged bytes


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_without_doc_tax_the_output_is_byte_for_byte_the_old_one(doc_type: ComposeDocType) -> None:
    source = builtin(doc_type).source
    assert source.count(BLOCK) == 1
    old_source = source.replace(BLOCK, "")
    ctx = sample_context(doc_type)
    assert _html(ctx) == _html(ctx, old_source)


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_the_blocks_sit_after_the_totals_and_before_the_signature(
    doc_type: ComposeDocType,
) -> None:
    html = _html(_ctx(doc_type, _lut()))
    assert html.index("tax-legend") < html.index('class="signature"')
    assert html.index("tax-legend") > html.index("totals")


# ---------------------------------------------------------------- AC6: agreement


@pytest.mark.parametrize("doc_type", INVOICE_TYPES)
def test_ac6_the_agreement_check_still_passes(doc_type: ComposeDocType) -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code="EXPORT_LUT",
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
        e_invoice_qr=QR,
    )
    ctx = _ctx(doc_type, snap)
    view = build_view(ctx)
    html = render(builtin(doc_type).source, view)
    assert check_agreement(shared_fields(ctx, view), html) == []
    plain = render(builtin(doc_type).source, build_view(sample_context(doc_type)))
    # The blocks print no shared field: what the check reads back is what it read before.
    assert extract_fields(html) == extract_fields(plain)


# ---------------------------------------------------------------- AC7: the PI too


def test_ac7_the_pi_prints_the_same_blocks_as_the_ci() -> None:
    snap = invoice_tax_snap(
        _de(),
        snapshot=None,
        treatment_code="INTRA_EU_SUPPLY",
        on=ON,
        e_invoice_scheme="SYNTH",
        e_invoice_reference="REF-1",
        e_invoice_qr="QR-1",
    )

    def blocks(doc_type: ComposeDocType) -> list[str]:
        html = _html(_ctx(doc_type, snap))
        return re.findall(r'<div class="(?:tax-legend|e-invoice)">.*?</div>', html)

    assert len(blocks(ComposeDocType.CI)) == 2
    assert blocks(ComposeDocType.PI) == blocks(ComposeDocType.CI)


def test_other_documents_never_print_the_blocks() -> None:
    for doc_type in ComposeDocType:
        if doc_type in INVOICE_TYPES:
            continue
        ctx = _ctx(doc_type, _lut())
        assert LUT_LEGEND not in _html(ctx), doc_type


# ---------------------------------------------------------------- which invoice a CI or PI prints


def _invoice(
    kind: InvoiceKind = InvoiceKind.COMMERCIAL,
    status: InvoiceStatus = InvoiceStatus.OPEN,
    ref: str | None = "INV/26-27/0001",
) -> Invoice:
    return Invoice(
        id=uuid.uuid4(),
        kind=kind.value,
        status=status.value,
        ref=ref,
        currency="USD",
        issue_date=ON,
        due_date=ON,
        total_amount=Decimal("100"),
        outstanding_amount=Decimal("100"),
    )


def test_a_ci_prints_the_shipments_one_issued_commercial_invoice() -> None:
    issued = _invoice()
    draft = _invoice(status=InvoiceStatus.DRAFT, ref=None)
    proforma = _invoice(kind=InvoiceKind.PROFORMA, ref="PI-1")
    cancelled = _invoice(status=InvoiceStatus.CANCELLED, ref="INV-X")
    rows = [draft, proforma, issued, cancelled]
    assert printed_invoice(ComposeDocType.CI, rows) is issued


def test_a_ci_prints_the_one_draft_when_nothing_is_issued() -> None:
    draft = _invoice(status=InvoiceStatus.DRAFT, ref=None)
    assert printed_invoice(ComposeDocType.CI, [draft]) is draft


def test_a_ci_with_two_invoices_prints_none() -> None:
    assert printed_invoice(ComposeDocType.CI, [_invoice(), _invoice(ref="INV-2")]) is None
    drafts = [_invoice(status=InvoiceStatus.DRAFT, ref=None) for _ in range(2)]
    assert printed_invoice(ComposeDocType.CI, drafts) is None
    assert printed_invoice(ComposeDocType.CI, []) is None


def test_a_pi_prints_the_proforma_carrying_its_number() -> None:
    first = _invoice(kind=InvoiceKind.PROFORMA, ref="PI-1")
    second = _invoice(kind=InvoiceKind.PROFORMA, ref="PRO-2")
    commercial = _invoice()
    rows = [second, commercial, first]
    assert printed_invoice(ComposeDocType.PI, rows, pi_number="PI-1") is first
    assert printed_invoice(ComposeDocType.PI, rows, pi_number="PI-9") is None
    assert printed_invoice(ComposeDocType.PI, [commercial, second], pi_number="PI-9") is second


# ---------------------------------------------------------------- one real PDF


@pytest.mark.skipif(
    not weasyprint_available(),
    reason="WeasyPrint needs Pango system libraries (macOS: DYLD_FALLBACK_LIBRARY_PATH)",
)
async def test_the_ci_pdf_carries_the_legend_and_the_irn() -> None:
    snap = invoice_tax_snap(
        _in(),
        snapshot=None,
        treatment_code="EXPORT_LUT",
        on=ON,
        e_invoice_scheme="IRN",
        e_invoice_reference=IRN,
        e_invoice_qr=QR,
    )
    out = await WeasyPrintRenderer().render(_html(_ctx(ComposeDocType.CI, snap)))
    assert out.is_pdf
    doc = pdfium.PdfDocument(out.data)
    try:
        text = " ".join(
            " ".join(doc[i].get_textpage().get_text_range().split()) for i in range(len(doc))
        )
    finally:
        doc.close()
    assert " ".join(LUT_LEGEND.split()) in text
    assert f"IRN: {IRN}" in text
