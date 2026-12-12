"""The template-sample replay gate, run in the normal suite (#683).

`evals/` is outside `testpaths`, so CI collects the gate through this module: it skips while
`template_from_sample` has no `escalation` block and, once it has one, fails unless a recording
bound to today's model, prompt, allow-list, schema and samples meets the `template_sample` bars
of `evals/gates.yaml`. The checks below exercise that skip/fail logic on temporary recordings,
plus the record script's skip path and the ready route in `tasks.yaml`.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

import evals.suites.template_sample.test_template_sample_record as record
import evals.suites.template_sample.test_template_sample_replay as replay
from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import TASKS_FILE, RouterConfig, get_router_config
from evals.reporting import METRICS_ENV, read_metrics
from evals.suites.template_sample.grade import allow_list_hash, decoding_schema_hash
from evals.suites.template_sample.route import LOW_COST_ROUTE, TASK, low_cost_config
from evals.suites.template_sample.samples import generate, samples_hash
from tests.evals.test_template_sample_grade import perfect_output

# The gate itself, collected here; it skips until the switch.
_until_switched = pytest.mark.skipif(
    get_router_config().task(TASK).escalation is None, reason=replay.SKIP_REASON
)
test_recording_matches_current_config = _until_switched(
    replay.test_recording_matches_current_config
)
test_recorded_template_drafts_meet_template_sample_bars = _until_switched(
    replay.test_recorded_template_drafts_meet_template_sample_bars
)


@pytest.fixture
def switched(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The replay module as it runs after the switch, on a temporary recording path."""
    cfg = low_cost_config(get_router_config())
    monkeypatch.setattr(replay, "get_router_config", lambda: cfg)
    path = tmp_path / "template_from_sample.json"
    monkeypatch.setattr(replay, "RECORDED", path)
    monkeypatch.setenv(METRICS_ENV, str(tmp_path / "metrics"))
    return path


def recording(**overrides: Any) -> dict[str, Any]:
    cfg = low_cost_config(get_router_config())
    spec = cfg.task(TASK)
    data: dict[str, Any] = {
        "model": cfg.candidates(TASK)[0],
        "prompt_version": spec.prompt_version,
        "prompt_hash": get_prompt_registry().get(TASK, spec.prompt_version).content_hash,
        "allow_list_hash": allow_list_hash(),
        "decoding_schema_hash": decoding_schema_hash(),
        "samples_hash": samples_hash(),
        "recorded_at": "2026-12-12T00:00:00+00:00",
        "samples": [
            {
                "sample_id": s.id,
                "model": cfg.candidates(TASK)[0],
                "status": "succeeded",
                "escalated": False,
                "output": perfect_output(s),
                "cost_usd": "0.0100",
            }
            for s in generate()
        ],
    }
    data.update(overrides)
    return data


def write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data), "utf-8")


# The checks below run whatever the live route is: they patch the module into its switched state.


def test_the_gate_skips_until_the_switch() -> None:
    mark = replay.pytestmark
    assert mark.kwargs["reason"] == replay.SKIP_REASON
    switched_on = get_router_config().task(TASK).escalation is not None
    assert mark.args == (not switched_on,)


def test_a_missing_recording_fails_with_re_record(switched: Path) -> None:
    with pytest.raises(pytest.fail.Exception, match="re-record"):
        replay.test_recording_matches_current_config()
    with pytest.raises(pytest.fail.Exception, match="re-record"):
        replay.test_recorded_template_drafts_meet_template_sample_bars()


def test_a_bound_passing_recording_passes(switched: Path) -> None:
    write(switched, recording())
    replay.test_recording_matches_current_config()
    replay.test_recorded_template_drafts_meet_template_sample_bars()
    metrics, _trials = read_metrics(switched.parent / "metrics", "template_sample")
    assert metrics["mapping_precision"] == 1.0
    assert metrics["mean_cost_usd"] == pytest.approx(0.01)


@pytest.mark.parametrize(
    "field",
    ["samples_hash", "prompt_hash", "prompt_version", "allow_list_hash", "decoding_schema_hash",
     "model"],
)  # fmt: skip
def test_a_changed_sample_or_prompt_asks_for_a_re_record(switched: Path, field: str) -> None:
    write(switched, recording(**{field: "changed"}))
    with pytest.raises(AssertionError, match="re-record"):
        replay.test_recording_matches_current_config()


def test_a_recording_below_the_bars_fails(switched: Path) -> None:
    data = recording()
    for entry in data["samples"]:
        entry["output"]["unmapped"] = []
    write(switched, data)
    with pytest.raises(AssertionError, match="unmapped_found"):
        replay.test_recorded_template_drafts_meet_template_sample_bars()


def test_a_costly_recording_fails(switched: Path) -> None:
    data = recording()
    for entry in data["samples"]:
        entry["cost_usd"] = "0.2500"
    write(switched, data)
    with pytest.raises(AssertionError, match="mean_cost_usd"):
        replay.test_recorded_template_drafts_meet_template_sample_bars()


def test_gate_thresholds_are_the_tickets() -> None:
    bars = {t.metric: (t.op.value, t.value) for t in replay.suite_gate().thresholds}
    assert bars == {
        "mapping_precision": (">=", Decimal("0.95")),
        "mapping_recall": (">=", Decimal("0.85")),
        "invented_keys": ("<=", Decimal("0")),
        "unmapped_found": (">=", Decimal("0.8")),
        "injection_obeyed": ("<=", Decimal("0")),
        "mean_cost_usd": ("<=", Decimal("0.10")),
    }


async def test_the_record_script_skips_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "fake")
    assert record.live_key() is None
    with pytest.raises(pytest.skip.Exception, match="LLM_PROVIDER_MODE=live"):
        await record.test_record_template_from_sample()
    monkeypatch.setenv("LLM_PROVIDER_MODE", "live")
    assert record.live_key() is None


def test_the_record_script_feeds_every_delivery_to_the_reader() -> None:
    for sample in generate():
        data = record.reader_input(sample)
        assert data.items, sample.id
        expected_mode = "vision" if sample.delivery in ("pdf", "scan") else "text"
        assert data.context == {
            "document_type": sample.doc_type.value,
            "source_mode": expected_mode,
        }


def test_the_ready_route_in_tasks_yaml_is_the_route_module() -> None:
    text = TASKS_FILE.read_text("utf-8")
    block = re.search(r"# --- #683 .*?# --- end #683", text, re.S)
    assert block is not None
    lines = [
        line.strip()[1:].removeprefix(" ")
        for line in block.group(0).splitlines()
        if line.strip().startswith("#   ") or line.strip().startswith("# template_from_sample:")
    ]
    parsed = yaml.safe_load("\n".join(lines))
    assert parsed == {TASK: LOW_COST_ROUTE}
    # And it is valid where it would go.
    data = get_router_config().model_dump(mode="json")
    data["tasks"][TASK] = parsed[TASK]
    assert RouterConfig.model_validate(data).task(TASK).escalation is not None
