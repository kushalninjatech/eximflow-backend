"""Offline gate for the `onboarding_import` switch (#691).

Grades the committed recordings of the `tasks.yaml` primary on the synthetic documents against the
`onboarding_import` bars in `evals/gates.yaml`. No network, no Docker. A model, prompt or sample
change makes it fail until `test_onboarding_record.py` is run again. Until the owner records the first
`recorded/<task>.json` the tests skip (the `onboarding_import` switch stays off until they pass).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.evals.gates import load_gates
from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from evals.suites.onboarding.grade import Grade, Recorded, grade
from evals.suites.onboarding.samples import HOME_COUNTRIES, generate

ROOT = Path(__file__).resolve().parents[3]
RECORDED = Path(__file__).parent / "recorded"
TASKS = {"onboarding_read": "text", "onboarding_read_vision": "vision"}
REREC = "re-record with evals/suites/onboarding/test_onboarding_record.py"


def _load(task: str) -> dict[str, Any]:
    path = RECORDED / f"{task}.json"
    if not path.exists():
        pytest.skip(f"{task} not recorded yet: run test_onboarding_record.py with OPENAI_API_KEY")
    data: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return data


def _graded(task: str, country: str | None = None) -> Grade:
    mode = TASKS[task]
    samples = [
        s for s in generate() if s.mode == mode and (country is None or s.home_country == country)
    ]
    ids = {s.id for s in samples}
    recorded = [
        Recorded(r["id"], r["status"], r["output"], Decimal(r["cost_usd"]))
        for r in _load(task)["samples"]
        if r["id"] in ids
    ]
    return grade(samples, recorded, get_router_config().task(task).escalation)


@pytest.mark.parametrize("task", list(TASKS))
def test_recordings_match_current_config(task: str) -> None:
    data = _load(task)
    cfg = get_router_config()
    spec = cfg.task(task)
    prompt = get_prompt_registry().get(task, spec.prompt_version)
    assert data["task"] == task, REREC
    assert data["model"] == cfg.candidates(task)[0], REREC
    assert data["prompt_version"] == spec.prompt_version, REREC
    assert data["prompt_hash"] == prompt.content_hash, REREC
    expected = [s.id for s in generate() if s.mode == TASKS[task]]
    assert [r["id"] for r in data["samples"]] == expected, REREC


@pytest.mark.parametrize("task", list(TASKS))
def test_recorded_onboarding_reading_meets_bars(task: str) -> None:
    result = _graded(task)
    report = {
        "task": task,
        "model": _load(task)["model"],
        **result.report(),
        "by_country": {c: _graded(task, c).report() for c in HOME_COUNTRIES},
    }
    out = ROOT / ".scratch" / "evals"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"onboarding_{task}.json").write_text(json.dumps(report, indent=2), "utf-8")
    gates = load_gates(ROOT / "evals" / "gates.yaml")
    suite = gates.jobs["onboarding_import"].suites[0]
    measured = result.gated()
    misses = [
        f"{t.metric} {t.op.value} {t.value}: measured {measured[t.metric]}"
        for t in suite.thresholds
        if not (task == "onboarding_read_vision" and t.metric == "evidence_found")
        and not t.holds(measured[t.metric])
    ]
    assert not misses, f"{task}: {misses}; offenders {result.offenders}; {REREC}"
