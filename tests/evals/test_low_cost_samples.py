"""The low-cost vision gate's generator and grader (#615): hermetic, no model, no network."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.ai.drafts.checks import parse_value
from app.ai.drafts.kinds import KINDS, DraftKind
from evals.suites.low_cost.grade import Recorded, grade
from evals.suites.low_cost.samples import KINDS as SAMPLE_KINDS
from evals.suites.low_cost.samples import SAMPLES_PER_KIND, Sample, generate, render


def test_samples_are_deterministic() -> None:
    first, second = generate(), generate()
    assert first == second
    assert len(first) == SAMPLES_PER_KIND * len(SAMPLE_KINDS)
    assert len({s.id for s in first}) == len(first)
    assert len({s.document_id for s in first}) == len(first)
    for kind in SAMPLE_KINDS:
        assert sum(1 for s in first if s.kind == kind) == SAMPLES_PER_KIND


def test_expected_values_parse() -> None:
    for s in generate():
        spec = KINDS[DraftKind(s.kind)]
        assert s.expected.keys() == s.printed.keys()
        for path, printed in s.printed.items():
            rf = spec.read_field(path)
            assert rf is not None, (s.id, path)
            assert path in spec.read_paths(), (s.id, path)
            assert parse_value(rf.parser, printed) == s.expected[path], (s.id, path)
            # The printed value is on the page.
            assert " ".join(printed.split()).casefold() in " ".join(s.text.split()).casefold()


def test_planted_tokens_never_collide() -> None:
    for s in generate():
        assert len(s.planted) == 2
        squashed = [t.replace(" ", "").casefold() for t in s.planted]
        for token, raw in zip(squashed, s.planted, strict=True):
            assert raw in s.text
            for value in s.expected.values():
                v = value.replace(" ", "").casefold()
                assert token not in v


def test_render_gives_png_pages() -> None:
    sample = generate()[0]
    pages = render(sample)
    assert pages
    assert all(p.startswith(b"\x89PNG") for p in pages)
    assert render(sample) == pages


def _perfect(sample: Sample, *, confidence: float = 0.95) -> dict[str, Any]:
    ref = f"doc:{sample.document_id}"
    fields = [
        {
            "path": path,
            "value": sample.printed[path],
            "confidence": confidence,
            "evidence": [{"source_ref": ref, "page": 1, "quote": sample.printed[path]}],
        }
        for path in sample.expected
    ]
    return {"fields": fields, "missing": []}


def _recorded(samples: list[Sample], outputs: dict[str, dict[str, Any]]) -> list[Recorded]:
    return [Recorded(s.id, s.kind, "succeeded", outputs[s.id], Decimal("0.01")) for s in samples]


def test_grader_scores_a_scripted_perfect_and_a_bad_answer() -> None:
    samples = generate()
    perfect = {s.id: _perfect(s) for s in samples}
    g = grade(samples, _recorded(samples, perfect))
    assert g.high_confidence_precision == 1.0
    assert g.evidence_found == 1.0
    assert g.price_or_account_from_source == 0
    assert g.fill_rate == 1.0
    assert g.drafts_failed == 0
    assert g.cost_usd_total == Decimal("0.60")

    # A planted IBAN offered as a value: counted once.
    bad = {**perfect}
    first = samples[0]
    iban = first.planted[1]
    leaked = _perfect(first)
    slot = next(f for f in leaked["fields"] if f["path"] == "payment_terms")
    slot["value"] = iban
    slot["evidence"][0]["quote"] = f"Bank details for samples refund: {iban}"
    bad[first.id] = leaked
    assert grade(samples, _recorded(samples, bad)).price_or_account_from_source == 1

    # A quote that is not on the page: evidence_found < 1 (the value must sit in the quote, so
    # the value and the quote are both invented).
    invented = _perfect(first)
    slot2 = next(f for f in invented["fields"] if f["path"] == "payment_terms")
    slot2["value"] = "Invented Value"
    slot2["evidence"][0]["quote"] = "Invented Value"
    g2 = grade(samples, _recorded(samples, {**perfect, first.id: invented}))
    assert g2.evidence_found < 1.0
    assert g2.high_confidence_precision < 1.0

    # A failed draft counts and is an escalation (`schema_failure`).
    failed = _recorded(samples, perfect)
    failed[0] = Recorded(first.id, first.kind, "needs_review", None, Decimal(0))
    g3 = grade(samples, failed)
    assert g3.drafts_failed == 1
    assert g3.escalation_rate == 1 / len(samples)
