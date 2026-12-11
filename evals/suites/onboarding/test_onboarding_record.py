"""Record `onboarding_read` / `onboarding_read_vision` answers of the low-cost primary (#691).

Run by hand, once per model or prompt change, with the owner's local key (never committed):

    LLM_PROVIDER_MODE=live OPENAI_API_KEY=... uv run pytest -q -p no:cacheprovider \
        evals/suites/onboarding/test_onboarding_record.py -m eval

It builds the real router with a live provider and a config copy where the task has no escalation
and only its `tasks.yaml` primary as candidate, runs every sample of the task's mode through
`OnboardingReader` / `OnboardingVisionReader` (production messages, per-call narrowing, the
handler's `prompt_vars`) and writes `recorded/<task>.json`, which `test_onboarding_replay.py`
grades offline. Skipped unless `LLM_PROVIDER_MODE=live` and `OPENAI_API_KEY` are both exported in
the process environment (`recording_key`). The opt-in is read from `os.environ` directly, never from
`Settings`: `Settings.llm_provider_mode` defaults to "live" and `.env` is not an opt-in, so a plain
`-m eval` run can never spend money here by accident.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.form_draft import output_type_for
from app.ai.readers.onboarding import (
    OnboardingReader,
    OnboardingVisionReader,
    refs_of,
    text_input,
    vision_input,
)
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.openai import OpenAIProvider
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.services.onboarding.reading import read_paths
from evals.suites.onboarding.samples import generate, render

pytestmark = pytest.mark.eval

RECORDED = Path(__file__).parent / "recorded"
TASKS = {"onboarding_read": "text", "onboarding_read_vision": "vision"}


REFUSED = "recording needs LLM_PROVIDER_MODE=live and OPENAI_API_KEY exported in the environment"


def recording_key(env: Mapping[str, str]) -> str | None:
    """The OpenAI key to record with, or None when the explicit live opt-in is missing.

    Pure: checks the exported environment only (no `Settings`, no `.env`, no SDK client).
    """
    if env.get("LLM_PROVIDER_MODE", "").strip() != "live":
        return None
    key = env.get("OPENAI_API_KEY", "").strip()
    return key or None


async def _record(task: str) -> None:
    key = recording_key(os.environ)
    if key is None:
        pytest.skip(REFUSED)
    cfg = get_router_config()
    spec = cfg.task(task)
    primary = cfg.candidates(task)[0]
    assert cfg.models[primary].provider == "openai"
    # Same task, no escalation, the primary alone: the gate measures the low-cost model.
    solo = spec.model_copy(update={"escalation": None, "primary": primary, "fallbacks": ()})
    bare = cfg.model_copy(update={"tasks": {**cfg.tasks, task: solo}})
    router = ModelRouter(
        bare,
        {"openai": OpenAIProvider.from_api_key(key)},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("20"), requests_per_minute=600
        ),
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    mode = TASKS[task]
    reader = OnboardingReader(router) if mode == "text" else OnboardingVisionReader(router)
    prompt = get_prompt_registry().get(task, spec.prompt_version)
    recorded: list[dict[str, Any]] = []
    total = Decimal(0)
    for sample in (s for s in generate() if s.mode == mode):
        file_id = str(sample.file_id)
        pages = render(sample)
        if mode == "text":
            data = text_input(file_id, pages)  # type: ignore[arg-type]
        else:
            data = vision_input(file_id, list(enumerate(pages, start=1)))  # type: ignore[arg-type]
        result = await reader.read_document(
            ctx,
            data,
            output_type=output_type_for(read_paths(), refs_of(data)),
            prompt_vars={
                "company_names": ", ".join(sample.company_names),
                "home_country": sample.home_country,
            },
            node=task,
        )
        total += result.cost_usd
        recorded.append(
            {
                "id": sample.id,
                "status": result.status.value,
                "output": result.output.model_dump(mode="json") if result.output else None,
                "cost_usd": str(result.cost_usd),
            }
        )
    RECORDED.mkdir(parents=True, exist_ok=True)
    (RECORDED / f"{task}.json").write_text(
        json.dumps(
            {
                "task": task,
                "model": primary,
                "prompt_version": spec.prompt_version,
                "prompt_hash": prompt.content_hash,
                "recorded_at": clock.now().isoformat(),
                "samples": recorded,
            },
            indent=1,
            sort_keys=True,
        )
        + "\n",
        "utf-8",
    )
    failed = sum(1 for r in recorded if r["output"] is None)
    print(f"recorded {len(recorded)} samples on {primary}: cost USD {total}, failed {failed}")  # noqa: T201


async def test_record_onboarding_read() -> None:
    await _record("onboarding_read")


async def test_record_onboarding_read_vision() -> None:
    await _record("onboarding_read_vision")
