"""Viet Nam's e-commercial invoice restated on Decree 254/2026 and unlinked from the export zero
rate (#525): the tax authority returns no per-invoice code for it, so a Vietnamese export invoice
is never asked for an e-invoice reference. Pack data plus the pure invoice-tax checks with
synthetic inputs."""

from __future__ import annotations

from datetime import date

from app.packs.facts import DayCount, FactStatus, StartEvent
from app.packs.registry import get_pack
from app.packs.vn import facts as vn_facts
from app.services.invoice_tax.checks import (
    InvoiceTaxFacts,
    ProblemKind,
    e_invoice_reference_problem,
    e_invoice_requirement,
    problems,
    snapshot,
)
from scripts import verify_report as vr

DECREE_254 = (
    "https://xdcs.cdnchinhphu.vn/446259493575335936/2026/7/13/"
    "254-ndcp-signed-hoa-don-dien-tu-1783935351029278986043.pdf"
)
DECREE_70_PAGE = (
    "https://xaydungchinhsach.chinhphu.vn/mot-so-noi-dung-moi-cua-nghi-dinh-so-70-2025-nd-cp-"
    "ve-hoa-don-chung-tu-119250403074719995.htm"
)
REGISTER_ID = "VN-E-INVOICE-DECREE-254"
VN_FACTS = "app/packs/vn/facts.py"
ON = date(2026, 12, 1)


def test_ac1_scheme_restated_on_decree_254() -> None:
    assert vn_facts.DECREE_254 == DECREE_254
    scheme = get_pack("VN").e_invoice_scheme("E_COMMERCIAL_INVOICE")
    assert scheme is not None
    assert scheme.status is FactStatus.VERIFIED
    # Decree 254/2026 joins the existing sources; nothing is dropped.
    assert set(scheme.provenance.sources) >= {DECREE_70_PAGE, vn_facts.CUSTOMS_LAW, DECREE_254}
    assert any(
        "Decree 254/2026/ND-CP" in n and "art. 43(2)" in n and "art. 8(3)" in n
        for n in scheme.notes
    )
    assert any("no per-invoice code" in n and "art. 12" in n for n in scheme.notes)
    assert not any("Decree 123/2020/ND-CP as amended" in n for n in scheme.notes)
    # The deadline is unchanged; only its citation moved to Decree 254/2026 art. 9(1).
    deadline = scheme.issue_deadline
    assert deadline is not None
    assert (deadline.start, deadline.days, deadline.day_count) == (
        StartEvent.CUSTOMS_CLEARANCE,
        1,
        DayCount.WORKING,
    )
    assert deadline.rule == (
        "No later than the next working day after customs clearance (Decree 254/2026 art. 9(1))"
    )
    # The phase start (Decree 70/2025 introduced the invoice type) stays.
    assert [p.starts for p in scheme.phases] == [date(2025, 6, 1)]
    assert scheme.reference_label is None
    assert scheme.reference_pattern is None


def test_ac2_export_treatment_unlinked() -> None:
    pack = get_pack("VN")
    export = pack.tax_treatment("EXPORT_ZERO_RATED")
    assert export is not None
    assert export.e_invoice is None
    assert export.status is FactStatus.VERIFIED
    assert export.effective_from == date(2025, 7, 1)
    # The scheme stays listed on the pack, but no VN treatment links to it.
    assert pack.e_invoice_scheme("E_COMMERCIAL_INVOICE") is not None
    assert not any(t.e_invoice == "E_COMMERCIAL_INVOICE" for t in pack.tax_treatments)


def test_ac3_no_reference_asked() -> None:
    export = get_pack("VN").tax_treatment("EXPORT_ZERO_RATED")
    assert export is not None
    scheme = get_pack("VN").e_invoice_scheme("E_COMMERCIAL_INVOICE")
    # Even with the seller in scope and nothing recorded, no reference is missing.
    for in_scope in (True, False):
        assert (
            e_invoice_reference_problem(
                export, in_scope=in_scope, recorded_scheme=None, reference=None
            )
            is None
        )
        assert e_invoice_requirement(export, in_scope=in_scope, scheme=scheme) is None
    # Context only: `problems` never emits e_invoice_reference_missing for any treatment
    # (tests/services/invoice_tax/test_checks.py), so AC3 rests on the two checks above.
    found = problems(export, InvoiceTaxFacts(issue_date=ON, buyer_country="US"), required=True)
    assert ProblemKind.E_INVOICE_REFERENCE_MISSING.value not in {p["kind"] for p in found}
    assert snapshot(export, ON)["e_invoice"] is None


def test_ac4_register_clean() -> None:
    register, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    assert REGISTER_ID not in {i.id for i in register.items}
    assert REGISTER_ID not in rendered
    assert REGISTER_ID not in result.marked_in
    text = (vr.ROOT / VN_FACTS).read_text(encoding="utf-8")
    assert "# --- #498" not in text
    assert vr.MARKER not in text
