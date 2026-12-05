"""Mexico proof of export (#518): what happens without the pedimento, and the sources showing that
the LIVA and its Reglamento set no deadline for it.

Expected values are read from the sources (Internet Archive copies read 2026-12-05), not from the
pack's code: Ley del IVA arts. 29 fr. I and 30 last paragraph, RLIVA art. 57 and ch. VI, Ley
Aduanera arts. 36, 36-A and 103.
"""

from __future__ import annotations

from app.packs.facts import EvidenceRule, FactStatus, TaxTreatment
from app.packs.registry import get_pack
from app.services.invoice_tax.evidence import EvidencePlan, task_detail, verify_note
from scripts import verify_report as vr

MX = get_pack("MX")
LIVA = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LIVA.pdf"
LIVA_COPY = (
    "https://web.archive.org/web/20261126163402/https://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LIVA.pdf"
)
RLIVA = "https://www.diputados.gob.mx/LeyesBiblio/regley/Reg_LIVA_250914.pdf"
RLIVA_COPY = (
    "https://web.archive.org/web/20261126163404/https://www.diputados.gob.mx/LeyesBiblio/regley/"
    "Reg_LIVA_250914.pdf"
)
LADUA = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LAdua.pdf"
LADUA_COPY = (
    "https://web.archive.org/web/20261030081859/http://www.diputados.gob.mx/LeyesBiblio/pdf/"
    "LAdua.pdf"
)
DATA_KEY = "pack:MX:tax_treatment:EXPORT_ZERO_RATE:evidence"


def _treatment_and_evidence() -> tuple[TaxTreatment, EvidenceRule]:
    treatment = MX.tax_treatment("EXPORT_ZERO_RATE")
    assert treatment is not None
    assert treatment.evidence is not None
    return treatment, treatment.evidence


def test_ac1_consequence_added() -> None:
    _, evidence = _treatment_and_evidence()
    assert evidence.documents == ("CUSTOMS_DEC",)
    assert evidence.deadline is None
    consequence = evidence.consequence
    assert consequence is not None
    assert consequence.startswith("The 0% rate applies only once the export is definitive")
    for cite in ("LIVA art. 30", "RLIVA art. 57", "Ley Aduanera art. 103"):
        assert cite in consequence


def test_ac2_sources_and_what() -> None:
    _, evidence = _treatment_and_evidence()
    p = evidence.provenance
    assert p.status is FactStatus.TO_VERIFY
    assert {LIVA, LIVA_COPY, RLIVA, RLIVA_COPY, LADUA, LADUA_COPY} <= set(p.sources)
    what = p.verify
    assert what is not None
    assert what.startswith("Tax adviser, Mexico:")
    assert "whether any deadline applies" not in what
    assert "LIVA arts. 29-31" in what
    assert "RLIVA ch. VI" in what
    assert "Confirm that the RMF sets none" in what
    assert "confirm the consequence wording" in what
    assert "Anexo 22 RGCE, which was not read" in what


def test_ac3_register_entry_anchors_the_evidence() -> None:
    entries = {e.id: e for e in vr.load_register().items}
    entry = entries["MX-EXPORT-EVIDENCE"]
    assert (entry.country, entry.expert) == ("MX", "tax adviser")
    assert any(a.data == DATA_KEY for a in entry.anchors)
    for url in (LIVA_COPY, RLIVA_COPY, LADUA_COPY):
        assert url in entry.source
    assert "2026-12-05" in entry.source
    # The anchor moved: the treatment's entry no longer carries it.
    assert all(a.data != DATA_KEY for a in entries["MX-EXPORT-ZERO-RATE"].anchors)
    # Every anchor of the entry matches (the data key and the RMF note in the code).
    _, result, _ = vr.build()
    marked = result.marked_in.get("MX-EXPORT-EVIDENCE", [])
    assert f"pack data `{DATA_KEY}`" in marked
    assert "app/packs/mx/facts.py" in marked
    assert not [s for s in result.stale if s[0] == "MX-EXPORT-EVIDENCE"]


def test_ac4_task_detail_has_consequence() -> None:
    # The ticket's example: an export invoice issued 2026-12-10 with an A1 pedimento; no due date.
    treatment, evidence = _treatment_and_evidence()
    plan = EvidencePlan(
        treatment=treatment,
        evidence=evidence,
        verify_note=verify_note(treatment, evidence, None),
        due=None,
        pending=False,
    )
    detail = task_detail(plan, {"CUSTOMS_DEC": "Customs Declaration"})
    assert detail.startswith("Needed: Customs Declaration (CUSTOMS_DEC).")
    assert "If missing: The 0% rate applies only once the export is definitive;" in detail
    assert "Ley Aduanera art. 103)." in detail
    assert "Confirm that the RMF sets none" in detail
    assert "No due date" not in detail
    assert plan.due is None
