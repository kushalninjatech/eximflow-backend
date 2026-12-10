"""Record Purser's answers in other languages with the real model (#700).

Run by hand, once per model or prompt change, with a local key (never committed):

    LLM_PROVIDER_MODE=live ANTHROPIC_API_KEY=... uv run pytest -q -p no:cacheprovider \
        evals/suites/purser_language/test_purser_language_record.py -m eval

Runs the 16 cases through the real router and `PurserPlanner` (prompt v2) on the sandbox toolbox
and writes `recorded/purser_planner.json`, which `test_purser_language_replay.py` grades offline.
Costs well under USD 2. Skipped unless `LLM_PROVIDER_MODE=live` and `ANTHROPIC_API_KEY` are set,
and, like every `-m eval` test, unless a second model family also has a key (`evals/conftest.py`,
`evals/families.py`): set e.g. `OPENAI_API_KEY` too, or the run skips silently.
"""

from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.purser.evals import SandboxToolbox
from app.ai.purser.language import language_rule, resolve
from app.ai.purser.planner import Done, PlannerSettings, PurserPlanner
from app.ai.purser.tools import TOOLS, permitted_tools
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter, RunContext
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.anthropic import AnthropicProvider
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from evals.suites.purser_language.cases import CASES, canned
from evals.suites.purser_language.grade import Answer, grade

pytestmark = pytest.mark.eval

TASK = "purser_planner"
RECORDED = Path(__file__).parent / "recorded" / "purser_planner.json"


async def test_record_purser_language() -> None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if os.environ.get("LLM_PROVIDER_MODE") != "live" or not key:
        pytest.skip("recording needs LLM_PROVIDER_MODE=live and ANTHROPIC_API_KEY")
    cfg = get_router_config()
    spec = cfg.task(TASK)
    primary = cfg.candidates(TASK)[0]
    router = ModelRouter(
        cfg,
        {"anthropic": AnthropicProvider.from_api_key(key)},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("5"), requests_per_minute=600
        ),
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    tools = permitted_tools(frozenset(t.permission for t in TOOLS), None)
    recorded: list[dict[str, Any]] = []
    answers: list[Answer] = []
    total = Decimal(0)
    for case in CASES:
        lang = resolve(case.answer_language, case.member_locale, "en")
        planner = PurserPlanner(
            router, SandboxToolbox(canned()), tools, settings=PlannerSettings(max_steps=4)
        )
        text, cost = "", Decimal(0)
        rejected: tuple[dict[str, str], ...] = ()
        async for event in planner.run(
            ctx,
            history=(),
            question=case.question,
            prompt_vars={
                "company_name": "Sandbox Exports",
                "today": "2026-12-10",
                "time_zone": "UTC",
                "user_name": "Language evaluation",
                "user_role": "owner",
                "memories": "(none yet)",
                "skill": "",
                "language_rule": language_rule(lang),
            },
            meta=RunContext(workflow="purser_language_eval", node=case.id),
        ):
            if isinstance(event, Done):
                text = event.result.text
                rejected = tuple(event.result.checked.rejected) if event.result.checked else ()
                cost = event.result.cost_usd
        total += cost
        answers.append(Answer(case.id, text, rejected))
        recorded.append(
            {
                "id": case.id,
                "answer": text,
                "rejected_citations": list(rejected),
                "cost_usd": str(cost),
            }
        )
    RECORDED.parent.mkdir(parents=True, exist_ok=True)
    RECORDED.write_text(
        json.dumps(
            {
                "model": primary,
                "prompt_version": spec.prompt_version,
                "prompt_hash": get_prompt_registry().get(TASK, spec.prompt_version).content_hash,
                "recorded_at": clock.now().isoformat(),
                "cases": recorded,
            },
            indent=1,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n",
        "utf-8",
    )
    result = grade(CASES, answers)
    print(  # noqa: T201
        f"recorded {len(recorded)} cases on {primary}: cost USD {total}, "
        f"language_match {result.language_match:.3f}, figures_exact {result.figures_exact:.3f}, "
        f"citations_valid {result.citations_valid:.3f}"
    )
    assert not result.misses(), result.misses()
