"""Offline gate for the `template_from_sample` switch to the low-cost model (#683).

Grades the committed recording of the `tasks.yaml` primary on the 27 synthetic sample formats
against the `template_sample` bars (job `form_drafts`) in `evals/gates.yaml`, and hands the
measured metrics to the nightly run (`latest.json`, suite `template_sample`). No network, no
Docker. A model, prompt, allow-list, schema or sample change makes it fail until
`test_template_sample_record.py` is run again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.ai.evals.gates import SuiteGate, load_gates
from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from evals.reporting import record_metrics
from evals.suites.template_sample.grade import (
    Grade,
    Recorded,
    allow_list_hash,
    decoding_schema_hash,
    grade,
)
from evals.suites.template_sample.samples import generate, samples_hash

ROOT = Path(__file__).resolve().parents[3]
RECORDED = Path(__file__).parent / "recorded" / "template_from_sample.json"
TASK = "template_from_sample"
SUITE = "template_sample"
REREC = "re-record with evals/suites/template_sample/test_template_sample_record.py"
SKIP_REASON = "template_from_sample is not switched to the low-cost tier (see ADR 0712)"

# The gate guards the switch: it applies once `template_from_sample` runs on a low-cost primary
# with an escalation block. Until then (#683 scoping) there is nothing to grade.
pytestmark = pytest.mark.skipif(
    get_router_config().task(TASK).escalation is None, reason=SKIP_REASON
)


def suite_gate() -> SuiteGate:
    gates = load_gates(ROOT / "evals" / "gates.yaml")
    return next(s for s in gates.jobs["form_drafts"].suites if s.suite == SUITE)


def _load() -> dict[str, Any]:
    if not RECORDED.exists():
        pytest.fail(f"no recording: {REREC}")
    data: dict[str, Any] = json.loads(RECORDED.read_text("utf-8"))
    return data


def graded() -> Grade:
    data = _load()
    recorded = [Recorded.from_json(r) for r in data["samples"]]
    return grade(recorded, generate(), spec=get_router_config().task(TASK).escalation)


def misses(result: Grade, gate: SuiteGate) -> list[str]:
    measured = result.gated()
    return [
        f"{t.metric} {t.op} {t.value}: measured {measured[t.metric]}"
        for t in gate.thresholds
        if not t.holds(measured[t.metric])
    ]


def test_recording_matches_current_config() -> None:
    data = _load()
    cfg = get_router_config()
    spec = cfg.task(TASK)
    prompt = get_prompt_registry().get(TASK, spec.prompt_version)
    assert data["model"] == cfg.candidates(TASK)[0], REREC
    assert data["prompt_version"] == spec.prompt_version, REREC
    assert data["prompt_hash"] == prompt.content_hash, REREC
    assert data["allow_list_hash"] == allow_list_hash(), REREC
    assert data["decoding_schema_hash"] == decoding_schema_hash(), REREC
    assert data["samples_hash"] == samples_hash(), REREC
    assert [r["sample_id"] for r in data["samples"]] == [s.id for s in generate()], REREC


def test_recorded_template_drafts_meet_template_sample_bars() -> None:
    result = graded()
    out = ROOT / ".scratch" / "evals"
    out.mkdir(parents=True, exist_ok=True)
    (out / "template_sample.json").write_text(json.dumps(result.report(), indent=2), "utf-8")
    record_metrics(SUITE, result.metrics())
    missed = misses(result, suite_gate())
    worst = sorted(result.per_sample, key=lambda s: (s.correct - s.expected, -s.invented))[:5]
    assert not missed, f"{missed}; worst samples {[s.report() for s in worst]}; {REREC}"
