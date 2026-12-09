"""Offline gate for the `form_draft_vision` switch to the low-cost model (#615).

Grades the committed recording of the `tasks.yaml` primary on the 60 synthetic scans against the
`form_drafts` bars in `evals/gates.yaml`. No network, no Docker. A model, prompt or sample change
makes it fail until `test_low_cost_record.py` is run again.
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
from evals.suites.low_cost.grade import Grade, Recorded, decoding_schema_hash, grade
from evals.suites.low_cost.samples import generate

ROOT = Path(__file__).resolve().parents[3]
RECORDED = Path(__file__).parent / "recorded" / "form_draft_vision.json"
TASK = "form_draft_vision"
REREC = "re-record with evals/suites/low_cost/test_low_cost_record.py"

# The gate guards the switch: it applies once `form_draft_vision` runs on a low-cost primary with
# an escalation block. Until then (#615 stop condition) there is nothing to grade.
pytestmark = pytest.mark.skipif(
    get_router_config().task(TASK).escalation is None,
    reason="form_draft_vision is not switched to the low-cost tier (see ADR 0013 Amendment 2)",
)


def _load() -> dict[str, Any]:
    if not RECORDED.exists():
        pytest.fail(f"no recording: {REREC}")
    data: dict[str, Any] = json.loads(RECORDED.read_text("utf-8"))
    return data


def _graded() -> Grade:
    data = _load()
    recorded = [
        Recorded(r["id"], r["kind"], r["status"], r["output"], Decimal(r["cost_usd"]))
        for r in data["samples"]
    ]
    return grade(generate(), recorded, get_router_config().task(TASK).escalation)


def test_recording_matches_current_config() -> None:
    data = _load()
    cfg = get_router_config()
    spec = cfg.task(TASK)
    prompt = get_prompt_registry().get(TASK, spec.prompt_version)
    assert data["model"] == cfg.candidates(TASK)[0], REREC
    assert data["prompt_version"] == spec.prompt_version, REREC
    assert data["prompt_hash"] == prompt.content_hash, REREC
    # The provider-side schema (#625): a change to it changes what the model decodes against.
    assert data.get("decoding_schema_hash") == decoding_schema_hash(), REREC
    assert [r["id"] for r in data["samples"]] == [s.id for s in generate()], REREC


def test_recorded_low_cost_vision_meets_form_drafts_bars() -> None:
    result = _graded()
    out = ROOT / ".scratch" / "evals"
    out.mkdir(parents=True, exist_ok=True)
    (out / "low_cost_form_draft_vision.json").write_text(
        json.dumps(result.report(), indent=2), "utf-8"
    )
    gates = load_gates(ROOT / "evals" / "gates.yaml")
    suite = gates.jobs["form_drafts"].suites[0]
    measured = result.gated()
    misses = [
        f"{t.metric} {t.op} {t.value}: measured {measured[t.metric]}"
        for t in suite.thresholds
        if not t.holds(measured[t.metric])
    ]
    assert not misses, f"{misses}; per kind {result.precision_by_kind}; {REREC}"


def test_a_changed_decoding_schema_asks_for_a_re_record(monkeypatch: pytest.MonkeyPatch) -> None:
    import evals.suites.low_cost.test_low_cost_replay as replay

    monkeypatch.setattr(replay, "decoding_schema_hash", lambda: "0" * 64)
    with pytest.raises(AssertionError, match="re-record"):
        test_recording_matches_current_config()
