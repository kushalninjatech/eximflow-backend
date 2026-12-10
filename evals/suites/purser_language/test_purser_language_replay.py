"""Offline gate for Purser's answer language (#700): grades the committed recording.

No network, no Docker. When `recorded/purser_planner.json` does not exist yet the test skips; once
it exists it must match today's model, prompt and cases, and meet the bars.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from evals.suites.purser_language.cases import CASES
from evals.suites.purser_language.grade import Answer, grade

RECORDED = Path(__file__).parent / "recorded" / "purser_planner.json"
TASK = "purser_planner"
REREC = "re-record with evals/suites/purser_language/test_purser_language_record.py"


def _load() -> dict[str, Any]:
    if not RECORDED.exists():
        pytest.skip(
            "purser_language not recorded yet: run test_purser_language_record.py "
            "with ANTHROPIC_API_KEY"
        )
    data: dict[str, Any] = json.loads(RECORDED.read_text("utf-8"))
    return data


def test_recorded_answers_meet_bars() -> None:
    data = _load()
    cfg = get_router_config()
    spec = cfg.task(TASK)
    prompt = get_prompt_registry().get(TASK, "v2")
    assert data["model"] in cfg.candidates(TASK), REREC
    assert data["prompt_version"] == spec.prompt_version == "v2", REREC
    assert data["prompt_hash"] == prompt.content_hash, REREC
    assert [c["id"] for c in data["cases"]] == [c.id for c in CASES], REREC
    answers = [Answer(c["id"], c["answer"], tuple(c["rejected_citations"])) for c in data["cases"]]
    misses = grade(CASES, answers).misses()
    assert not misses, f"{misses}; {REREC}"
