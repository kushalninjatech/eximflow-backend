"""UAE proof of export (#516): any one of Executive Regulation art. 30(1)(b)'s combinations."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from app.packs.ae.facts import (
    VAT_REGULATION_MOF,
    VAT_REGULATION_MOF_READ,
    VAT_REGULATION_PRE_2024,
)
from app.packs.facts import EvidenceRule, FactStatus, StartEvent
from app.packs.registry import get_pack
from scripts import verify_report as vr
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

ZERO_RATED = "EXPORT_ZERO_RATED"
FACTS = Path(__file__).resolve().parents[2] / "app" / "packs" / "ae" / "facts.py"


def _evidence() -> EvidenceRule:
    t = get_pack("AE").tax_treatment(ZERO_RATED)
    assert t is not None
    assert t.evidence is not None
    return t.evidence


@pytest.mark.parametrize(
    "held",
    [
        {"CUSTOMS_DEC", "SWB"},
        {"CUSTOMS_DEC", "AWB"},
        {"CUSTOMS_DEC", "CMR"},
        {"EXIT_CONFIRMATION"},
    ],
)
def test_ac1_any_one_combination(held: set[str]) -> None:
    ev = _evidence()
    assert ev.documents == ()  # nothing is needed in every case
    assert ev.complete(held)
    # Holding more than one combination is complete too.
    assert ev.complete(held | {"COO"})


@pytest.mark.parametrize("held", [set(), {"CUSTOMS_DEC"}, {"SWB", "AWB"}])
def test_ac1_incomplete_without_a_whole_combination(held: set[str]) -> None:
    assert not _evidence().complete(held)


def test_ac1_codes_are_known_document_types() -> None:
    ev = _evidence()
    assert set(ev.codes) >= {"CUSTOMS_DEC", "SWB", "AWB", "CMR", "BL", "EXIT_CONFIRMATION"}
    assert set(ev.codes) <= KNOWN_DOCUMENT_TYPES
    # Customs suspension (route 3) is not data: a bare customs declaration would close every task.
    assert ("CUSTOMS_DEC",) not in ev.any_of


def test_ac2_deadline_and_consequence_kept() -> None:
    ev = _evidence()
    assert ev.status is FactStatus.TO_VERIFY
    assert ev.deadline is not None
    assert (ev.deadline.start, ev.deadline.days, ev.deadline.months) == (
        StartEvent.TIME_OF_SUPPLY,
        90,
        None,
    )
    assert "customs declaration proving the suspension of customs duties" in ev.deadline.rule
    assert "art. 30(7)" in ev.deadline.rule
    assert ev.consequence is not None
    assert ev.consequence.startswith("Standard rate (5%) applies")
    assert "art. 30(9)" in ev.consequence
    assert VAT_REGULATION_MOF in ev.provenance.sources
    assert VAT_REGULATION_MOF.startswith("https://mof.gov.ae/")
    assert VAT_REGULATION_MOF_READ in ev.provenance.sources
    assert "read 2026-12-05" in VAT_REGULATION_MOF_READ
    what = ev.provenance.verify or ""
    assert "shipping certificate is also needed" in what
    assert "15 Nov 2024" in what
    # The ticket's example: an air export supplied 1 Mar 2027, with the declaration and the AWB.
    assert ev.complete({"CUSTOMS_DEC", "AWB"})
    assert date(2027, 3, 1) + timedelta(days=ev.deadline.days) == date(2027, 5, 30)


def test_ac3_bl_flagged() -> None:
    ev = _evidence()
    assert "BL" in ev.codes
    assert ("CUSTOMS_DEC", "BL") in ev.any_of
    lines = FACTS.read_text(encoding="utf-8").splitlines()
    [start] = [n for n, line in enumerate(lines) if vr.MARKER in line and '"BL"' in line]
    note: list[str] = []
    for line in lines[start:]:
        if not line.startswith("#"):
            break
        note.append(line)
    text = " ".join(note)
    assert "15 Nov 2024" in text
    assert "Bill of lading" in text
    assert "VAT_REGULATION_PRE_2024" in text
    assert VAT_REGULATION_PRE_2024 in ev.provenance.sources


def test_ac3_register_entry_anchors_the_notes() -> None:
    items = {i.id: i for i in vr.load_register().items}
    entry = items["AE-EXPORT-EVIDENCE"]
    assert "2026-12-05" in entry.source
    assert VAT_REGULATION_MOF in entry.source
    assert "EXIT_CONFIRMATION" in entry.assumed
    shipping = items["AE-EXPORT-SHIPPING-CERTIFICATE"]
    assert shipping.country == "AE"


def test_ac4_pack_contents_clean() -> None:
    assert problems(get_pack("AE")) == []
    _, result, _ = vr.build()
    assert not result.problems
    assert not result.unregistered
    assert not result.stale
