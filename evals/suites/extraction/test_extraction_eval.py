"""Extraction eval on real models (BUILD_PROMPT §9.1, M3 acceptance): calibrate thresholds on half
of the synthetic golden set, then measure auto-accept precision, coverage, ECE and cost per
document on the other half. Run with `uv run pytest evals -m eval`."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.ai.confidence import TARGET_PRECISION, threshold_for_precision
from app.clients.llm.base import LLMProvider
from evals.conftest import write_report
from evals.reporting import record_metrics
from evals.suites.extraction.metrics import labelled_scores, report
from evals.suites.extraction.runner import run_extraction_eval
from evals.synth.generate import golden_set

pytestmark = pytest.mark.eval


async def test_auto_accept_precision_on_held_out_documents(
    providers: dict[str, LLMProvider], shipments_count: int
) -> None:
    shipments = golden_set(max(shipments_count, 2), seed=101, degrade_share=0.3)
    calibration, holdout = shipments[::2], shipments[1::2]
    first = await run_extraction_eval(calibration, providers=providers)
    thresholds: dict[str, Decimal] = {}
    for key, pairs in labelled_scores(first.outcomes).items():
        choice = threshold_for_precision(
            [s for s, _ in pairs], [c for _, c in pairs], target=TARGET_PRECISION, min_support=10
        )
        if choice is not None:
            thresholds[key] = max(Decimal(str(choice.threshold)), Decimal("0.5"))
    second = await run_extraction_eval(holdout, providers=providers, thresholds=thresholds)
    clean = [o for o in second.outcomes if not o.degraded]
    scans = [o for o in second.outcomes if o.degraded]

    write_report(
        "extraction",
        {
            "calibration": first.report.as_dict(),
            "holdout": second.report.as_dict(),
            "holdout_clean": report(clean, documents=0).overall.as_dict(),
            "holdout_scans": report(scans, documents=0).overall.as_dict(),
            "thresholds": {k: str(v) for k, v in thresholds.items()},
        },
    )
    r = second.report
    precisions = [
        k.auto_accept_precision for k in r.per_key.values() if k.auto_accept_precision is not None
    ]
    measured = {"coverage": r.overall.coverage or 0.0}
    if precisions:
        measured["auto_accept_precision.min_field_type"] = min(precisions)
    record_metrics("extraction", measured)
    assert r.unboxed_auto_accepted == 0  # every auto-accepted field has evidence
    if r.overall.auto_accepted:
        assert (r.overall.auto_accept_precision or 0) >= TARGET_PRECISION
