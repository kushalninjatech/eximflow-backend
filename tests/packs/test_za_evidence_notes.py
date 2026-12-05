"""South Africa proof of export (#521): the verified EXPORT_ZERO_RATED evidence rule stays as it is,
and the two findings on it (one transport document for the mode; the 90+90-day proof window) are
register items with verify notes, for the owner's decision on #499."""

from __future__ import annotations

from pathlib import Path

from scripts.verify_report import ROOT, build, load_register

from app.packs.facts import FactStatus, StartEvent
from app.packs.za import PACK
from app.packs.za import facts as za_facts

IN_30_PDF = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "LAPD-IntR-IN-2012-30-Documentary-Proof-Movable-Goods-Consignment-Address-Export-Country.pdf"
)
IN_31_PDF = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "Legal-IntR-IN-31-Documentary-proof-required-for-the-zero-rating-of-goods-or-services.pdf"
)
READ = "read 2026-12-05"
NOTES = {
    "ZA-EXPORT-PROOF-ALTERNATIVES": "the ZA export proof needs one transport document for the mode",
    "ZA-EXPORT-PROOF-WINDOW": "the ZA export proof window is 90 days after the 90-day export deadline",
}
FACTS = Path(za_facts.__file__)


def test_ac1_verified_rule_untouched() -> None:
    treatment = PACK.tax_treatment("EXPORT_ZERO_RATED")
    assert treatment is not None
    assert treatment.status is FactStatus.VERIFIED
    rule = treatment.evidence
    assert rule is not None
    assert rule.documents == (
        "CUSTOMS_DEC", "CI", "PO", "BL", "SWB", "AWB", "CMR", "PAYMENT_ADVICE",
    )  # fmt: skip
    assert rule.documents == za_facts.EXPORT_PROOF
    assert rule.deadline is not None
    assert rule.deadline.start is StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT
    assert rule.deadline.days == 90
    assert rule.consequence == (
        "Without the proof, output tax is accounted for; it can be reclaimed within "
        "5 years once the proof is obtained."
    )
    assert rule.status is FactStatus.VERIFIED
    assert rule.provenance.sources == (za_facts.IN_30, za_facts.IN_31)
    assert treatment.provenance.sources == (za_facts.IN_30, za_facts.IN_31)


def test_ac2_notes_sit_in_one_delimited_block_at_the_end() -> None:
    text = FACTS.read_text(encoding="utf-8")
    start = text.index("# --- #521 proof-of-export findings (verify notes)")
    end = text.index("# --- end #521")
    assert start < end
    assert text[end:].strip() == "# --- end #521"  # the very end of the file
    block = text[start:end]
    for note in NOTES.values():
        assert block.count(note) == 1
        line = next(ln for ln in block.splitlines() if note in ln)
        assert "TODO(verify)" in line
    # The proposed grouping and the 180-day window are written down, not applied.
    assert 'documents=("CUSTOMS_DEC", "CI", "PO", "PAYMENT_ADVICE")' in block
    assert 'any_of=(("BL",), ("SWB",), ("AWB",), ("CMR",))' in block
    assert "days=180" in block
    assert "EARLIER_OF_INVOICE_OR_PAYMENT" in block
    assert "7(a)" in block
    assert "7(d)" in block


def test_ac2_register_entries_anchor_the_notes_and_cite_the_sources() -> None:
    items = {i.id: i for i in load_register().items}
    for item_id, note in NOTES.items():
        assert item_id in items, item_id
        item = items[item_id]
        assert item.country == "ZA"
        assert item.expert == "tax adviser"
        assert IN_30_PDF in item.source
        assert IN_31_PDF in item.source
        assert READ in item.source
        assert any(a.path == "app/packs/za/facts.py" and a.text == note for a in item.anchors)
    assert "never closes" in items["ZA-EXPORT-PROOF-ALTERNATIVES"].why
    assert "90 days early" in items["ZA-EXPORT-PROOF-WINDOW"].why


def test_ac2_notes_are_registered_and_anchors_match() -> None:
    _, result, _ = build(ROOT)
    for item_id in NOTES:
        assert "app/packs/za/facts.py" in result.marked_in.get(item_id, []), item_id
        assert not [s for s in result.stale if s[0] == item_id]
    assert not [o for o in result.unregistered if o.path == "app/packs/za/facts.py"]
