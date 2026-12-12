"""EU proof of export (#514): exit certification for exports, art. 45a evidence for intra-EU
supplies, neither with a union deadline."""

from __future__ import annotations

from app.packs.eu.einvoice import MEMBER_STATE_TREATMENTS
from app.packs.eu.facts import TAX_TREATMENTS, VAT_DIRECTIVE
from app.packs.facts import FactStatus, TaxTreatment
from app.packs.registry import get_pack
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

A = ("CMR", "BL", "SWB", "AWB", "FREIGHT_INV")
B = ("INS", "PAYMENT_ADVICE")


def _union(code: str) -> TaxTreatment:
    treatment = get_pack("EU").tax_treatment(code)
    assert treatment is not None
    assert treatment.member_state is None
    return treatment


def test_ac1_export_needs_exit_certification() -> None:
    evidence = _union("EXPORT_EXEMPT").evidence
    assert evidence is not None
    assert {"CUSTOMS_DEC", "EXIT_CONFIRMATION"} <= set(evidence.codes)
    assert {"CUSTOMS_DEC", "EXIT_CONFIRMATION"} <= set(evidence.documents)
    assert evidence.deadline is None
    assert evidence.consequence is None
    assert evidence.provenance.status is FactStatus.TO_VERIFY
    sources = evidence.provenance.sources
    assert any(s.startswith(VAT_DIRECTIVE) and "art. 131" in s for s in sources)
    assert any("CELEX:02015R2447" in s and "art. 334(1)" in s for s in sources)
    assert all("read 2026-12-05" in s for s in sources)
    # The declaration alone no longer closes the task.
    assert not evidence.complete({"CUSTOMS_DEC"})
    assert evidence.complete({"CUSTOMS_DEC", "EXIT_CONFIRMATION"})


def test_ac2_intra_eu_presumption_shape() -> None:
    treatment = _union("INTRA_EU_SUPPLY")
    evidence = treatment.evidence
    assert evidence is not None
    assert evidence.provenance.status is FactStatus.TO_VERIFY
    assert evidence.deadline is None
    assert evidence.consequence is None
    assert evidence.complete({"CMR", "BL"})
    assert evidence.complete({"CMR", "INS"})
    assert not evidence.complete({"CMR"})
    assert not evidence.complete({"INS", "PAYMENT_ADVICE"})
    assert not evidence.complete(set())
    # Art. 45a(1): two different (a) items, or one (a) with one (b)(i). Containment only: a later
    # ticket may add alternatives (e.g. a (b)(ii)/(b)(iii) document type).
    sets = [set(s) for s in evidence.any_of]
    a_pairs = [{x, y} for i, x in enumerate(A) for y in A[i + 1 :]]
    ab_pairs = [{x, y} for x in A for y in B]
    assert all(pair in sets for pair in (*a_pairs, *ab_pairs))
    assert len(evidence.any_of) >= 20
    # Every (a)x(a) pair is listed before any (a)x(b) pair.
    last_aa = max(sets.index(p) for p in a_pairs)
    assert all(sets.index(p) > last_aa for p in ab_pairs)
    what = evidence.provenance.verify or ""
    assert all(a in what for a in ("independent", "tenth day", "rebut", "SWB", "AWB", "notary"))
    assert any("CELEX:32018R1912" in s for s in evidence.provenance.sources)
    assert any(s.startswith(VAT_DIRECTIVE) and "art. 138" in s for s in evidence.provenance.sources)
    # The treatment itself is untouched: still verified, its notes say nothing about evidence.
    assert treatment.provenance.status is FactStatus.VERIFIED
    assert treatment.provenance.verify is None
    assert treatment.legend_required
    assert not any("45a" in n or "tenth day" in n for n in treatment.notes)


def test_ac3_variants_copy_union_evidence() -> None:
    union = {t.code: t for t in TAX_TREATMENTS}
    variants = [t for t in MEMBER_STATE_TREATMENTS if t.code == "INTRA_EU_SUPPLY"]
    assert {v.member_state for v in variants} >= {"IT", "PL"}
    for variant in variants:
        assert variant.evidence is not None
        if variant.member_state != "PL":
            assert variant.evidence == union["INTRA_EU_SUPPLY"].evidence
            assert variant.evidence is not union["INTRA_EU_SUPPLY"].evidence  # its own copy
    for state in ("IT",):
        narrowed = get_pack("EU").narrowed_to(state).tax_treatment("INTRA_EU_SUPPLY")
        assert narrowed is not None
        assert narrowed.evidence == union["INTRA_EU_SUPPLY"].evidence


def test_ac4_pack_contents_clean() -> None:
    pack = get_pack("EU")
    assert problems(pack) == []
    for treatment in (*TAX_TREATMENTS, *MEMBER_STATE_TREATMENTS):
        if treatment.evidence is not None:
            assert set(treatment.evidence.codes) <= KNOWN_DOCUMENT_TYPES
