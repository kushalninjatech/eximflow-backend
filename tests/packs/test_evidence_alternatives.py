"""Evidence rules with alternatives (#511): "a customs declaration and one of these transport
documents". `documents` keeps meaning "every one of these"; `any_of` adds a choice of complete
sets. Synthetic rules only."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.constants import TradeDirection
from app.packs.base import CountryPack
from app.packs.coverage import Depth, TierRow, pack_tier
from app.packs.facts import EvidenceRule, verified
from app.packs.registry import get_pack

SOURCE = verified("https://example.test/synthetic-vat-notice")


def test_ac1_complete_with_one_alternative() -> None:
    rule = EvidenceRule(documents=("CUSTOMS_DEC",), any_of=(("BL",), ("AWB",)), provenance=SOURCE)
    assert rule.codes == ("CUSTOMS_DEC", "BL", "AWB")
    assert rule.complete({"CUSTOMS_DEC", "AWB"})
    assert rule.complete({"CUSTOMS_DEC", "BL", "COO"})
    assert not rule.complete({"CUSTOMS_DEC"})
    assert not rule.complete({"BL", "AWB"})
    assert not rule.complete(set())


def test_ac1_documents_only_keeps_all_of() -> None:
    rule = EvidenceRule(documents=("CUSTOMS_DEC", "BL"), provenance=SOURCE)
    assert rule.any_of == ()
    assert rule.codes == ("CUSTOMS_DEC", "BL")
    assert rule.complete(["CUSTOMS_DEC", "BL"])
    assert not rule.complete(["CUSTOMS_DEC"])
    assert not rule.complete(["BL"])


def test_ac1_alternatives_only_and_multi_document_sets() -> None:
    # UAE route 1 as a pack would write it (ticket §7): DNF, no `documents`.
    rule = EvidenceRule(
        any_of=(
            ("CUSTOMS_DEC", "SWB"),
            ("CUSTOMS_DEC", "AWB"),
            ("CUSTOMS_DEC", "CMR"),
            ("EXIT_CONFIRMATION",),
        ),
        provenance=SOURCE,
    )
    assert rule.codes == ("CUSTOMS_DEC", "SWB", "AWB", "CMR", "EXIT_CONFIRMATION")
    assert rule.complete({"CUSTOMS_DEC", "AWB"})
    assert rule.complete({"EXIT_CONFIRMATION"})
    assert not rule.complete({"CUSTOMS_DEC"})
    assert not rule.complete({"SWB", "AWB", "CMR"})


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"documents": (), "any_of": ()}, "evidence names its documents"),
        ({}, "evidence names its documents"),
        ({"any_of": (("BL",), ())}, "an evidence alternative names its documents"),
        ({"any_of": (("BL", "BL"),)}, "documents of an evidence alternative are listed once"),
        ({"any_of": (("BL", "COO"), ("COO", "BL"))}, "evidence alternatives are listed once"),
        ({"any_of": (("AWB",), ("AWB",))}, "evidence alternatives are listed once"),
        (
            {"documents": ("CUSTOMS_DEC",), "any_of": (("CUSTOMS_DEC", "BL"), ("AWB",))},
            "a document needed in every case isn't repeated in an alternative",
        ),
        ({"documents": ("CI", "CI"), "any_of": (("BL",),)}, "evidence documents are listed once"),
    ],
)
def test_ac2_invalid_rules_rejected(values: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=f"^{message}$"):
        EvidenceRule(provenance=SOURCE, **values)  # type: ignore[arg-type]


def test_coverage_counts_alternatives_only_evidence() -> None:
    # A pack whose export evidence names only alternatives keeps its INVOICE_TAX depth (#511).
    pack = get_pack("AE")
    treatments = tuple(
        dataclasses.replace(
            t,
            evidence=dataclasses.replace(
                t.evidence, documents=(), any_of=tuple((code,) for code in t.evidence.codes)
            ),
        )
        if t.direction is TradeDirection.EXPORT and t.evidence is not None
        else t
        for t in pack.tax_treatments
    )
    alternatives = dataclasses.replace(pack, tax_treatments=treatments)
    assert any(
        t.evidence is not None and not t.evidence.documents and t.evidence.any_of
        for t in alternatives.tax_treatments
    )

    def depth(p: CountryPack) -> Depth:
        tier = pack_tier(p, has_destination_rule_pack=False)
        (row,) = [r for r in tier.rows if r.row is TierRow.INVOICE_TAX]
        return row.depth

    assert depth(pack) is Depth.DEEP
    assert depth(alternatives) is Depth.DEEP
