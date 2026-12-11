"""Money-at-risk eval (#671): the low-cost primary of `money_at_risk_rank` and
`money_at_risk_draft` against the golden set in `cases.py` and the bars in `metrics.py`.

Recorded mode (default, offline, in CI through `tests/evals/test_money_at_risk_replay.py`): grades
`recorded/money_at_risk.json`, bound to today's model, prompts and cases.

Recording (by hand, once per model, prompt or case change; costs about USD 0.01):

    LLM_PROVIDER_MODE=live GOOGLE_API_KEY=... uv run pytest -q -p no:cacheprovider \\
        evals/suites/money_at_risk/test_money_at_risk_eval.py -m eval -k record
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from app.core import clock
from evals.suites.money_at_risk.cases import DRAFT_CASES, RANK_CASES
from evals.suites.money_at_risk.runner import (
    TASKS,
    Answer,
    answer_all,
    grade,
    live_router,
    primary,
    replay_router,
)

ROOT = Path(__file__).resolve().parents[3]
RECORDED = Path(__file__).parent / "recorded" / "money_at_risk.json"
REREC = "re-record with `-m eval -k record` (see this module's docstring)"


def _prompt_hashes() -> dict[str, str]:
    cfg = get_router_config()
    return {t: get_prompt_registry().get(t, cfg.task(t).prompt_version).content_hash for t in TASKS}


def _load() -> dict[str, Any]:
    if not RECORDED.exists():
        pytest.fail(f"no recording: {REREC}")
    data: dict[str, Any] = json.loads(RECORDED.read_text("utf-8"))
    return data


def test_golden_set_size() -> None:
    assert len(RANK_CASES) >= 10
    assert len(DRAFT_CASES) >= 6
    assert len({c.id for c in RANK_CASES}) == len(RANK_CASES)
    # The urgency bar is satisfiable: at most three items must be in the top 3.
    assert all(len(c.must_be_top3) <= 3 for c in RANK_CASES)
    assert any(c.must_be_top3 for c in RANK_CASES)


def test_recording_matches_current_config() -> None:
    data = _load()
    assert data["model"] == primary(), REREC
    assert data["prompt_hashes"] == _prompt_hashes(), REREC
    assert [r["id"] for r in data["rank"]] == [c.id for c in RANK_CASES], REREC
    assert [r["id"] for r in data["draft"]] == [c.id for c in DRAFT_CASES], REREC


async def test_recorded_low_cost_model_meets_the_bars() -> None:
    data = _load()
    ranks, drafts = await answer_all(replay_router(data))
    report = grade(data["model"], ranks, drafts)
    out = ROOT / ".scratch" / "evals"
    out.mkdir(parents=True, exist_ok=True)
    (out / "money_at_risk.json").write_text(
        json.dumps({"model": report.model, **report.metrics()}, indent=2, default=str), "utf-8"
    )
    assert not report.misses(), (report.misses(), report.failures())


@pytest.mark.eval
async def test_record_money_at_risk() -> None:
    key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if os.environ.get("LLM_PROVIDER_MODE") != "live" or not key:
        pytest.skip("recording needs LLM_PROVIDER_MODE=live and GOOGLE_API_KEY")
    cfg = get_router_config()
    model = primary(cfg)
    assert cfg.models[model].provider == "google"
    from app.clients.llm.google import GoogleProvider

    ranks, drafts = await answer_all(live_router(GoogleProvider.from_api_key(key)))

    def rows(answers: list[Answer]) -> list[dict[str, Any]]:
        return [{"id": a.id, "output": a.output, "cost_usd": str(a.cost_usd)} for a in answers]

    report = grade(model, ranks, drafts)
    RECORDED.write_text(
        json.dumps(
            {
                "model": model,
                "prompt_hashes": _prompt_hashes(),
                "recorded_at": clock.now().isoformat(),
                "metrics": {k: str(v) for k, v in report.metrics().items()},
                "cost_usd": str(report.cost_usd),
                "rank": rows(ranks),
                "draft": rows(drafts),
            },
            indent=1,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n",
        "utf-8",
    )
    print(report.metrics(), report.failures())  # noqa: T201 - the eval's output is its report
