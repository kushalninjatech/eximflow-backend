"""South Africa proof of export (#524): the verified EXPORT_ZERO_RATED evidence rule needs the
commercial and customs papers plus one transport document, and falls due 180 days after the earlier
of invoice or payment (SARS IN 30 paras 5.1 and 7(a)); #521's verify notes are gone."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from scripts.verify_report import load_register

from app.packs.facts import EvidenceRule, FactStatus, StartEvent
from app.packs.registry import get_pack
from app.packs.za import PACK
from app.packs.za import facts as za_facts
from app.services.calendars.business_days import calendar_for
from app.services.invoice_tax.evidence import ShipmentDates, evidence_due
from tests.packs.pack_contents import problems

IN_30_PDF = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "LAPD-IntR-IN-2012-30-Documentary-Proof-Movable-Goods-Consignment-Address-Export-Country.pdf"
)
IN_31_PDF = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "Legal-IntR-IN-31-Documentary-proof-required-for-the-zero-rating-of-goods-or-services.pdf"
)
CORE = {"CUSTOMS_DEC", "CI", "PO", "PAYMENT_ADVICE"}
FACTS = Path(za_facts.__file__)


def _rule() -> EvidenceRule:
    treatment = PACK.tax_treatment("EXPORT_ZERO_RATED")
    assert treatment is not None
    assert treatment.evidence is not None
    return treatment.evidence


def test_ac1_one_transport_document() -> None:
    rule = _rule()
    assert rule.complete(CORE | {"BL"})
    assert rule.complete(CORE | {"AWB"})
    assert rule.complete(CORE | {"SWB"})
    assert rule.complete(CORE | {"CMR"})
    assert not rule.complete(CORE)  # no transport document
    assert not rule.complete((CORE - {"PO"}) | {"BL"})  # no order or contract
    assert not rule.complete((CORE - {"CUSTOMS_DEC"}) | {"BL", "AWB"})
    # Each transport document is an alternative on its own, never needed alongside another.
    for code in ("BL", "SWB", "AWB", "CMR"):
        assert (code,) in rule.any_of
        assert code not in rule.documents
    assert set(rule.documents) >= CORE


def test_ac2_ninety_plus_ninety() -> None:
    rule = _rule()
    deadline = rule.deadline
    assert deadline is not None
    assert deadline.start is StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT
    assert deadline.days == 180
    assert deadline.months is None
    invoice = date(2026, 12, 10)
    calendar = calendar_for("ZA", invoice)
    assert evidence_due(rule, ShipmentDates(issue_date=invoice), calendar) == date(2027, 6, 8)
    # A payment received after the invoice doesn't move the start.
    later = ShipmentDates(issue_date=invoice, paid_on=date(2026, 12, 20))
    assert evidence_due(rule, later, calendar) == date(2027, 6, 8)
    advance = ShipmentDates(issue_date=invoice, paid_on=date(2026, 12, 1))
    assert evidence_due(rule, advance, calendar) == date(2027, 5, 30)  # a Sunday: not moved
    assert "5.1" in deadline.rule
    assert "7(a)" in deadline.rule
    assert "7(d)" in deadline.rule


def test_ac3_provenance_and_codes() -> None:
    treatment = PACK.tax_treatment("EXPORT_ZERO_RATED")
    assert treatment is not None
    rule = _rule()
    assert rule.status is FactStatus.VERIFIED
    assert treatment.status is FactStatus.VERIFIED
    for fact in (rule, treatment):
        sources = fact.provenance.sources
        assert IN_30_PDF in sources
        assert IN_31_PDF in sources
        reads = [s for s in sources if not s.startswith("https://")]
        assert any("Interpretation Note 30" in s and "read 2026-12-05" in s for s in reads)
        assert any("Interpretation Note 31" in s and "read 2026-12-05" in s for s in reads)
    assert rule.consequence == (
        "Without the proof, output tax is accounted for; it can be reclaimed within "
        "5 years once the proof is obtained."
    )
    # The rule names the same codes as before, grouped; EXPORT_PROOF itself is unchanged.
    assert set(rule.codes) == set(za_facts.EXPORT_PROOF)
    assert set(za_facts.EXPORT_PROOF_ALL) | set(za_facts.EXPORT_PROOF_TRANSPORT) == set(
        za_facts.EXPORT_PROOF
    )
    assert not set(za_facts.EXPORT_PROOF_ALL) & set(za_facts.EXPORT_PROOF_TRANSPORT)
    assert za_facts.EXPORT_PROOF == (
        "CUSTOMS_DEC", "CI", "PO", "BL", "SWB", "AWB", "CMR", "PAYMENT_ADVICE",
    )  # fmt: skip
    # The retention row and the retained record types still keep every proof code.
    proof = next(r for r in PACK.retention if r.code == "EXPORT_PROOF")
    assert proof.document_types == za_facts.EXPORT_PROOF
    assert proof.years == 5
    assert proof.start is StartEvent.END_OF_CALENDAR_YEAR
    assert proof.status is FactStatus.TO_VERIFY
    assert proof.provenance.sources == (za_facts.IN_30,)
    assert set(za_facts.EXPORT_PROOF) <= za_facts.RETAINED_RECORD_TYPES
    # Treatment notes: road and rail documents, and what customs documentation means.
    assert any("road manifest" in n and "rail consignment note" in n for n in treatment.notes)
    assert any("acquittal" in n for n in treatment.notes)


def test_ac4_notes_and_register_entries_removed() -> None:
    text = FACTS.read_text(encoding="utf-8")
    assert "#521" not in text
    marker = "TODO" + "(verify)"
    assert marker not in text[text.index("# --- #524") : text.index("# --- end #524")]
    ids = {i.id for i in load_register().items}
    assert "ZA-EXPORT-PROOF-ALTERNATIVES" not in ids
    assert "ZA-EXPORT-PROOF-WINDOW" not in ids
    assert "ZA-EXPORT-PROOF-RETENTION" in ids  # the other ZA entries stay


def test_ac5_pack_contents_clean() -> None:
    assert problems(get_pack("ZA")) == []
