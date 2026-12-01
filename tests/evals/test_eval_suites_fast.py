"""The eval suites' deterministic variant (normal test run): the fake provider is scripted from
ground truth, so these prove the pipeline and the metric code, not model quality. The real-model
variants live in `evals/` and run with `uv run pytest evals -m eval`."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.ai.confidence import threshold_for_precision
from evals.suites.check.runner import run_check_eval
from evals.suites.extraction.metrics import FieldOutcome, labelled_scores, report
from evals.suites.extraction.runner import run_extraction_eval
from evals.synth.generate import SynthShipment, golden_set

# ---------------------------------------------------------------- metrics code


def test_metrics_compute_exact_numbers() -> None:
    outcomes = [
        FieldOutcome("CI", "a", None, "1", "1", True, 0.99, auto_accepted=True, boxed=True),
        FieldOutcome("CI", "a", None, "2", "3", False, 0.40),
        FieldOutcome("CI", "a", None, "4", None, False),  # missed
        FieldOutcome("CI", "a", None, None, "9", False, 0.30),  # invented
        FieldOutcome("PL", "b", None, "5", "5", True, 0.90, auto_accepted=True, boxed=False),
    ]
    r = report(outcomes, documents=2, cost_usd=Decimal("0.10"))
    a = r.per_key["a"]
    assert (a.truths, a.predictions, a.correct) == (3, 3, 1)
    assert a.precision == pytest.approx(1 / 3)
    assert a.recall == pytest.approx(1 / 3)
    assert a.auto_accept_precision == 1.0
    assert a.coverage == pytest.approx(1 / 3)
    assert r.overall.truths == 4
    assert r.overall.auto_accepted == 2
    assert r.unboxed_auto_accepted == 1
    assert r.cost_per_document == Decimal("0.05")
    assert 0 <= (a.ece or 0) <= 1
    assert r.as_dict()["per_key"]["b"]["coverage"] == 1.0  # type: ignore[index]
    assert labelled_scores(outcomes)["a"] == [(0.99, True), (0.40, False), (0.30, False)]


def test_empty_metrics_are_none_not_errors() -> None:
    r = report([], documents=0)
    assert r.overall.precision is None
    assert r.overall.coverage is None
    assert r.overall.ece is None
    assert r.cost_per_document == 0


# ---------------------------------------------------------------- extraction pipeline


@pytest.fixture(scope="module")
def shipments() -> list[SynthShipment]:
    return golden_set(6, seed=7, degrade_share=0.35)


async def test_uncalibrated_extraction_reads_everything_but_accepts_nothing(
    shipments: list[SynthShipment],
) -> None:
    result = await run_extraction_eval(shipments, misread_rate=0.2)
    r = result.report
    assert r.documents == sum(len(s.files) for s in shipments)
    assert r.overall.truths > 300
    assert r.overall.recall is not None
    assert r.overall.recall > 0.9
    assert r.overall.precision is not None
    assert r.overall.precision > 0.9
    assert r.overall.auto_accepted == 0
    assert r.overall.coverage == 0
    assert r.cost_usd > 0
    assert r.cost_per_document > 0
    assert all(s.status.value == "succeeded" for s in result.states)
    assert {s.text_mode.value for s in result.states if s.text_mode} >= {"text", "ocr"}


async def test_calibrated_thresholds_auto_accept_only_what_is_right(
    shipments: list[SynthShipment],
) -> None:
    first = await run_extraction_eval(shipments, misread_rate=0.2, seed=1)
    thresholds: dict[str, Decimal] = {}
    for key, pairs in labelled_scores(first.outcomes).items():
        choice = threshold_for_precision(
            [s for s, _ in pairs], [c for _, c in pairs], target=0.995, min_support=5
        )
        if choice is not None:
            thresholds[key] = max(Decimal(str(choice.threshold)), Decimal("0.5"))
    assert thresholds
    second = await run_extraction_eval(shipments, thresholds=thresholds, misread_rate=0.2, seed=2)
    r = second.report
    assert r.overall.auto_accepted > 0
    assert (r.overall.coverage or 0) > 0.3
    # Misreads never auto-accept: their quotes aren't on the page or the second reader disagrees.
    assert r.overall.auto_accept_precision == 1.0
    assert r.unboxed_auto_accepted == 0  # every auto-accepted field has evidence
    scans = [o for o in second.outcomes if o.degraded and o.auto_accepted]
    assert all(o.correct for o in scans)


# ---------------------------------------------------------------- document check


def test_check_golden_set_full_blocking_recall_and_no_false_positives() -> None:
    shipments = golden_set(36, seed=11, degrade_share=0)
    r = run_check_eval(shipments)
    assert r.expected >= 15
    assert r.blocking_recall == 1.0, r.as_dict()["missed"]
    assert r.false_positive_rate < 0.05, r.as_dict()["unexplained"]


async def test_extracted_values_flow_into_the_check_with_full_recall() -> None:
    """End to end on clean documents: ExtractionGraph output -> field matrix -> checks."""
    shipments = [s for s in golden_set(8, seed=5, degrade_share=0) if s.labels]
    result = await run_extraction_eval(shipments, misread_rate=0.0)
    extracted: dict[int, dict[str, list[tuple[str, int | None, str]]]] = {}
    states = iter(result.states)
    for s in shipments:
        per_doc: dict[str, list[tuple[str, int | None, str]]] = {}
        for kind in s.files:
            state = next(states)
            per_doc[kind] = [(f.key, f.row, f.value) for f in state.fields]
        extracted[s.master.seed] = per_doc
    r = run_check_eval(shipments, extracted)
    assert r.blocking_recall == 1.0
    assert r.false_positive_rate < 0.05
