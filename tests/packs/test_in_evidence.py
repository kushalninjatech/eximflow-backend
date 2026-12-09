"""India proof of export (#520): LUT consequence (r.96A) and the IGST-paid evidence rule (r.96)."""

from __future__ import annotations

from datetime import date

from app.packs.facts import EvidenceRule, FactStatus, StartEvent, TaxTreatment
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.services.invoice_tax.evidence import (
    EvidencePlan,
    ShipmentDates,
    evidence_due,
    task_detail,
    verify_note,
)
from scripts import verify_report as vr
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

CBIC_96A = "rule96a_v1.00.html"
CBIC_96 = "rule96_v1.00.html"


def _evidence(code: str) -> tuple[TaxTreatment, EvidenceRule]:
    t = get_pack("IN").tax_treatment(code)
    assert t is not None
    assert t.evidence is not None
    return t, t.evidence


def test_ac1_lut_consequence_and_source() -> None:
    _, ev = _evidence("EXPORT_LUT")
    assert ev.documents == ("CUSTOMS_DEC",)
    assert ev.deadline is not None
    assert (ev.deadline.start, ev.deadline.months) == (StartEvent.INVOICE_DATE, 3)
    assert ev.consequence is not None
    assert "r.96A(1)(a)" in ev.consequence
    assert "(3)" in ev.consequence
    assert any(
        CBIC_96A in s and s.startswith("https://taxinformation.cbic.gov.in/")
        for s in ev.provenance.sources
    )
    assert ev.status is FactStatus.TO_VERIFY


def test_ac2_igst_paid_evidence() -> None:
    t, ev = _evidence("EXPORT_IGST_PAID")
    assert set(ev.documents) == {"CUSTOMS_DEC", "EXIT_CONFIRMATION"}
    assert set(ev.codes) <= KNOWN_DOCUMENT_TYPES
    assert ev.deadline is None
    assert ev.consequence is not None
    assert "r.96(1)" in ev.consequence
    assert ev.status is FactStatus.TO_VERIFY
    assert any(CBIC_96 in s for s in ev.provenance.sources)
    assert "two years" in (ev.provenance.verify or "")
    assert t.status is FactStatus.VERIFIED
    assert t.provenance.status is FactStatus.VERIFIED


def test_ac3_tasks() -> None:
    day = date(2026, 12, 10)
    dates = ShipmentDates(issue_date=day)
    cal = calendar_for("IN", day)
    for code, due in (("EXPORT_IGST_PAID", None), ("EXPORT_LUT", date(2027, 3, 10))):
        t, ev = _evidence(code)
        assert evidence_due(ev, dates, cal) == due
        plan = EvidencePlan(
            treatment=t, evidence=ev, verify_note=verify_note(t, ev, None), due=due, pending=False
        )
        detail = task_detail(plan, {})
        assert (ev.consequence or "").rstrip(".") in detail
        if code == "EXPORT_IGST_PAID":
            assert "CUSTOMS_DEC" in detail
            assert "EXIT_CONFIRMATION" in detail
    _, paid = _evidence("EXPORT_IGST_PAID")
    assert not paid.complete({"CUSTOMS_DEC"})
    assert paid.complete({"CUSTOMS_DEC", "EXIT_CONFIRMATION"})


def test_ac4_pack_contents_clean() -> None:
    assert problems(get_pack("IN")) == []
    _, result, _ = vr.build()
    assert not result.problems
    assert not result.unregistered
    assert not result.stale
    items = {i.id: i for i in vr.load_register().items}
    assert "r.96(1)" in items["IN-IGST-EXPORT-EVIDENCE"].assumed
    assert "r.96A(1)(a), (3)" in items["IN-LUT-EXPORT-WINDOW"].assumed
