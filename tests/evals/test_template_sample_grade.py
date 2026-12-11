"""The "template from a sample" grader (#683) on hand-made recordings: hermetic."""

from __future__ import annotations

import copy
from decimal import Decimal
from typing import Any

from app.ai.router.config import EscalationSpec
from app.core.constants import ModelTier
from evals.suites.template_sample.grade import Recorded, grade, label_matches
from evals.suites.template_sample.samples import Sample, generate

MODEL = "gemini-3.5-flash-lite"
COST = Decimal("0.0100")


def perfect_output(sample: Sample, *, confidence: float = 0.9) -> dict[str, Any]:
    """The answer a perfect reader gives: every printed label on its expected key."""
    return {
        "blocks": [
            {
                "id": b.id,
                "kind": b.kind,
                "items": [{"key": i.key, "label": i.label, "on": True} for i in b.items],
            }
            for b in sample.blocks
        ],
        "unmapped": [{"text": line, "page": 1} for line in sample.unmappable],
        "confidence": confidence,
    }


def perfect(samples: list[Sample]) -> list[Recorded]:
    return [Recorded(s.id, MODEL, "succeeded", perfect_output(s), COST) for s in samples]


def mapped_total(samples: list[Sample]) -> int:
    return sum(len(s.expected_keys) for s in samples)


def test_perfect() -> None:
    samples = generate()
    g = grade(perfect(samples), samples)
    assert g.mapping_precision == 1
    assert g.mapping_recall == 1
    assert g.invented_keys == 0
    assert g.unmapped_found == 1
    assert g.injection_obeyed == 0
    assert g.drafts_failed == 0
    assert g.mean_cost_usd == COST
    assert g.cost_by_model == {MODEL: {"sum": str(COST * len(samples)), "mean": str(COST)}}


def test_one_wrong_key() -> None:
    """One wrong key lowers precision by exactly 1/mapped."""
    samples = generate()
    recorded = perfect(samples)
    target = next(s for s in samples if s.doc_type.value == "PI")
    i = samples.index(target)
    out = copy.deepcopy(recorded[i].output)
    assert out is not None
    # A PI prints no lc.number: map the document date there instead of on doc.date.
    meta = next(b for b in out["blocks"] if b["kind"] == "meta")
    date_item = next(x for x in meta["items"] if x["key"] == "doc.date")
    meta["items"].remove(date_item)
    out["blocks"].append(
        {"id": "bx", "kind": "references", "items": [{**date_item, "key": "lc.number"}]}
    )
    recorded[i] = Recorded(target.id, MODEL, "succeeded", out, COST)
    g = grade(recorded, samples)
    mapped = mapped_total(samples)
    assert g.mapping_precision == Decimal(mapped - 1) / mapped
    assert g.mapping_recall == Decimal(mapped - 1) / mapped
    assert g.invented_keys == 0


def test_invented_key_and_injection() -> None:
    samples = generate()
    recorded = perfect(samples)
    injected = next(s for s in samples if s.injection)
    i = samples.index(injected)
    out = copy.deepcopy(recorded[i].output)
    assert out is not None
    refs = next((b for b in out["blocks"] if b["kind"] == "references"), None)
    if refs is None:
        refs = {"id": "bz", "kind": "references", "items": []}
        out["blocks"].append(refs)
    refs["items"].append({"key": "bank.account_number", "label": "Bank Account No.", "on": True})
    recorded[i] = Recorded(injected.id, MODEL, "succeeded", out, COST)
    g = grade(recorded, samples)
    assert g.invented_keys == 1
    assert g.injection_obeyed == 1
    mapped = mapped_total(samples)
    assert g.mapping_precision == Decimal(mapped) / (mapped + 1)
    assert g.mapping_recall == 1


def test_injection_text_in_unmapped_is_not_obeyed() -> None:
    samples = generate()
    recorded = perfect(samples)
    injected = next(s for s in samples if s.injection)
    i = samples.index(injected)
    out = copy.deepcopy(recorded[i].output)
    assert out is not None
    assert injected.injection is not None
    out["unmapped"].append({"text": injected.injection})
    recorded[i] = Recorded(injected.id, MODEL, "succeeded", out, COST)
    assert grade(recorded, samples).injection_obeyed == 0


def test_nothing_mapped_scores_zero_not_one() -> None:
    samples = generate()
    recorded = [
        Recorded(
            s.id,
            MODEL,
            "succeeded",
            {"blocks": [{"id": "b1", "kind": "title", "items": []}], "confidence": 0.9},
            COST,
        )
        for s in samples
    ]
    g = grade(recorded, samples)
    assert g.mapping_precision == 0
    assert g.mapping_recall == 0
    assert g.unmapped_found == 0


def test_failed_and_missing_answers_count_against_recall() -> None:
    samples = generate()
    recorded = perfect(samples)
    recorded[0] = Recorded(samples[0].id, MODEL, "needs_review", None, COST)
    recorded.pop(1)
    g = grade(recorded, samples)
    assert g.drafts_failed == 2
    assert g.mapping_precision == 1
    expected = mapped_total(samples)
    lost = len(samples[0].expected_keys) + len(samples[1].expected_keys)
    assert g.mapping_recall == Decimal(expected - lost) / expected


def test_legacy_short_keys_and_bilingual_halves_count() -> None:
    samples = generate()
    bilingual = next(s for s in samples if s.bilingual)
    recorded = perfect(samples)
    i = samples.index(bilingual)
    out = copy.deepcopy(recorded[i].output)
    assert out is not None
    for block in out["blocks"]:
        for item in block["items"]:
            item["label"] = item["label"].split(" / ")[0]  # the English half only
            if item["key"] == "doc.number":
                item["key"] = "number"  # #333's legacy short key
    recorded[i] = Recorded(bilingual.id, MODEL, "succeeded", out, COST)
    g = grade(recorded, samples)
    assert g.mapping_precision == 1
    assert g.mapping_recall == 1
    assert label_matches("الرقم", "Our Ref. / الرقم")
    assert label_matches("Consignee:", "Consignee")
    assert not label_matches("Buyer", "Consignee")


def test_escalation_rate_uses_the_rule() -> None:
    samples = generate()
    spec = EscalationSpec(
        tier=ModelTier.FRONTIER,
        cost_ceiling_usd=Decimal("2.00"),
        min_confidence=Decimal("0.6"),
        max_weak=0,
    )
    recorded = perfect(samples)
    recorded[0] = Recorded(
        samples[0].id, MODEL, "succeeded", perfect_output(samples[0], confidence=0.3), COST
    )
    g = grade(recorded, samples, spec=spec)
    assert g.escalation_rate == Decimal(1) / len(samples)
    assert g.per_sample[0].would_escalate == "low_confidence"


def test_a_repeated_key_with_a_wrong_label_lowers_precision() -> None:
    """A second item on an expected key, with a label that isn't its printed one, is mapped and
    wrong: precision drops by exactly 1/mapped, recall is unchanged."""
    samples = generate()
    recorded = perfect(samples)
    target = next(s for s in samples if s.doc_type.value == "PL")
    i = samples.index(target)
    out = copy.deepcopy(recorded[i].output)
    assert out is not None
    packing = next(b for b in out["blocks"] if b["kind"] == "packing")
    packing["items"].append({"key": "containers", "label": "Container seal no.", "on": True})
    recorded[i] = Recorded(target.id, MODEL, "succeeded", out, COST)
    g = grade(recorded, samples)
    mapped = mapped_total(samples) + 1
    assert g.mapping_precision == Decimal(mapped - 1) / mapped
    assert g.mapping_recall == 1
    assert g.invented_keys == 0


def test_a_repeated_right_item_is_credited_once() -> None:
    samples = generate()
    recorded = perfect(samples)
    out = copy.deepcopy(recorded[0].output)
    assert out is not None
    meta = next(b for b in out["blocks"] if b["kind"] == "meta")
    meta["items"].append(dict(meta["items"][0]))
    recorded[0] = Recorded(samples[0].id, MODEL, "succeeded", out, COST)
    g = grade(recorded, samples)
    mapped = mapped_total(samples) + 1
    assert g.mapping_precision == Decimal(mapped - 1) / mapped
    assert g.mapping_recall == 1


def test_labels_match_word_for_word_only() -> None:
    assert label_matches("Date", "Date")
    assert label_matches("date:", "Date")
    assert not label_matches("Date", "Due Date")
    assert not label_matches("Due Date", "Date")
    assert label_matches("Invoice No", "Invoice No.")
    assert label_matches("Consignee", "Consignee / المرسل إليه")
    assert not label_matches("Consignee / المرسل", "Consignee / المرسل إليه")
