"""Canada proof of export (#517): the evidence rule on the zero-rated export treatment.

Expected values are read from the sources (read 2026-12-05), not from the pack's code: Excise Tax
Act Sch. VI Part V ss.1 and 12 (current to 2026-11-12) and CRA GST/HST Memorandum 4.5.2 (August
2014) paras 4, 9, 16 and 21.
"""

from __future__ import annotations

import pytest

from app.packs.facts import EvidenceRule, FactStatus, TaxEffect, TaxTreatment
from app.packs.registry import get_pack
from app.services.invoice_tax.evidence import EvidencePlan, task_detail, verify_note
from scripts import verify_report as vr
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

CA = get_pack("CA")
ETA_PAGE = "https://laws-lois.justice.gc.ca/eng/acts/E-15/page-140.html"
MEMO = (
    "https://www.canada.ca/en/revenue-agency/services/forms-publications/publications/4-5-2/"
    "exports-tangible-personal-property.html"
)
S12_PAGE = "https://laws-lois.justice.gc.ca/eng/acts/E-15/page-122.html"
DATA_KEY = "pack:CA:tax_treatment:EXPORT_ZERO_RATED:evidence"


def _treatment_and_evidence() -> tuple[TaxTreatment, EvidenceRule]:
    treatment = CA.tax_treatment("EXPORT_ZERO_RATED")
    assert treatment is not None
    assert treatment.evidence is not None
    return treatment, treatment.evidence


def test_ac1_evidence_rule() -> None:
    _, evidence = _treatment_and_evidence()
    p = evidence.provenance
    assert p.status is FactStatus.TO_VERIFY
    assert any(s.startswith(ETA_PAGE) for s in p.sources)
    assert any(s.startswith(MEMO) and "read 2026-12-05" in s for s in p.sources)
    assert p.verify is not None
    assert "s.12" in p.verify
    assert "CUSTOMS_DEC" in p.verify
    assert evidence.deadline is None
    assert evidence.consequence is None
    assert "CI" in evidence.documents
    assert {("BL",), ("SWB",), ("AWB",), ("CMR",)} <= set(evidence.any_of)
    assert evidence.complete({"CI", "BL"})
    assert evidence.complete({"CI", "AWB"})
    assert not evidence.complete({"BL"})
    assert not evidence.complete({"CI"})
    assert "CUSTOMS_DEC" not in evidence.codes


@pytest.mark.parametrize("transport", ["BL", "SWB", "AWB", "CMR"])
def test_ac1_each_transport_alternative_completes_with_invoice(transport: str) -> None:
    _, evidence = _treatment_and_evidence()
    assert evidence.complete({"CI", transport})
    assert not evidence.complete({transport})


def test_ac1_transport_documents_without_invoice_stay_incomplete() -> None:
    _, evidence = _treatment_and_evidence()
    assert not evidence.complete({"BL", "SWB", "AWB", "CMR"})


def test_ac2_treatment_unchanged() -> None:
    treatment, _ = _treatment_and_evidence()
    assert treatment.provenance.status is FactStatus.VERIFIED
    assert treatment.provenance.sources == (S12_PAGE,)
    assert treatment.legal_basis == "Excise Tax Act Schedule VI Part V s.12"
    assert treatment.effect is TaxEffect.ZERO_RATED
    assert any("s.1" in n for n in treatment.notes)


def test_ac3_pack_contents_clean() -> None:
    _, evidence = _treatment_and_evidence()
    assert set(evidence.codes) <= KNOWN_DOCUMENT_TYPES
    assert problems(CA) == []
    entries = {e.id: e for e in vr.load_register().items}
    for entry_id in (
        "CA-EXPORT-EVIDENCE",
        "CA-EXPORT-EVIDENCE-S12",
        "CA-EXPORT-EVIDENCE-CONSEQUENCE",
    ):
        entry = entries[entry_id]
        assert (entry.country, entry.expert) == ("CA", "tax adviser")
        assert "2026-12-05" in entry.source
    assert any(a.data == DATA_KEY for a in entries["CA-EXPORT-EVIDENCE"].anchors)
    _, result, _ = vr.build()
    assert f"pack data `{DATA_KEY}`" in result.marked_in.get("CA-EXPORT-EVIDENCE", [])
    for entry_id in ("CA-EXPORT-EVIDENCE-S12", "CA-EXPORT-EVIDENCE-CONSEQUENCE"):
        assert "app/packs/ca/facts.py" in result.marked_in.get(entry_id, [])
    assert not [s for s in result.stale if s[0].startswith("CA-EXPORT-EVIDENCE")]


def test_task_detail_lists_invoice_and_one_transport_document() -> None:
    # The ticket's example: a sea shipment invoiced 2026-12-10; the task has no due date.
    treatment, evidence = _treatment_and_evidence()
    plan = EvidencePlan(
        treatment=treatment,
        evidence=evidence,
        verify_note=verify_note(treatment, evidence, None),
        due=None,
        pending=False,
    )
    labels = {"CI": "Commercial Invoice", "BL": "Bill of Lading", "SWB": "Sea Waybill"}
    detail = task_detail(plan, labels)
    assert detail.startswith(
        "Needed: Commercial Invoice (CI). And one of: Bill of Lading (BL); or Sea Waybill (SWB)"
    )
    assert "If missing" not in detail
    assert plan.due is None
