"""Egypt: proof of export for EXPORT_ZERO_RATED (#519), the Customs export certificate (Form No. 13
Customs) as EXIT_CONFIRMATION, with no deadline or consequence found."""

from __future__ import annotations

from app.packs.eg.facts import VAT_REGULATIONS
from app.packs.facts import Destination, FactStatus, TaxEffect
from app.packs.registry import get_pack
from tests.packs.pack_contents import document_types, problems

LAW = "https://eta.gov.eg/sites/default/files/2024-02/Law-english-no.67-2016.pdf.pdf"
REGULATIONS = "https://eta.gov.eg/sites/default/files/2024-02/VAT-Executive-Regulations-English.pdf"


def test_ac1_export_certificate() -> None:
    evidence = get_pack("EG").tax_treatment("EXPORT_ZERO_RATED").evidence
    assert evidence is not None
    assert "EXIT_CONFIRMATION" in evidence.documents
    assert evidence.status is FactStatus.TO_VERIFY
    assert evidence.deadline is None
    assert evidence.consequence is None
    assert VAT_REGULATIONS == REGULATIONS
    assert REGULATIONS in evidence.provenance.sources
    assert any("read 2026-12-05" in s for s in evidence.provenance.sources)
    what = evidence.provenance.verify or ""
    assert "Form No. 13" in what
    assert "EXIT_CONFIRMATION" in what
    assert "Services exports" in what


def test_ac1_certificate_alone_completes_the_evidence() -> None:
    evidence = get_pack("EG").tax_treatment("EXPORT_ZERO_RATED").evidence
    assert evidence is not None
    assert evidence.complete({"EXIT_CONFIRMATION"})
    assert not evidence.complete(set())


def test_ac2_treatment_unchanged() -> None:
    treatment = get_pack("EG").tax_treatment("EXPORT_ZERO_RATED")
    assert treatment.status is FactStatus.VERIFIED
    assert treatment.provenance.sources == (LAW,)
    assert treatment.provenance.verify is None
    assert treatment.legal_basis == "VAT Law 67/2016 art. 3"
    assert treatment.name == "Export, zero-rated"
    assert treatment.applies_when == (
        "Goods and services exported under the conditions of the Executive Regulations"
    )
    assert treatment.destinations == (Destination.ABROAD,)
    assert treatment.effect is TaxEffect.ZERO_RATED
    assert treatment.e_invoice == "ETA_E_INVOICE"


def test_ac3_pack_contents_clean() -> None:
    pack = get_pack("EG")
    assert problems(pack) == []
    assert "EXIT_CONFIRMATION" in set(document_types(pack))
