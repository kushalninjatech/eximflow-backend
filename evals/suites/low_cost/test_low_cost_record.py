"""Record `form_draft_vision` answers of the low-cost primary on the synthetic scans (#615).

Run by hand, once per model or prompt change, with the owner's local key (never committed):

    LLM_PROVIDER_MODE=live GOOGLE_API_KEY=... uv run pytest -q -p no:cacheprovider \
        evals/suites/low_cost/test_low_cost_record.py -m eval

It builds the real router with live providers and a config copy where `form_draft_vision` has no
escalation and only its `tasks.yaml` primary as candidate, runs every sample through
`FormDraftVisionReader` (the production messages and per-call narrowing) and writes
`recorded/form_draft_vision.json`, which `test_low_cost_replay.py` grades offline. Costs about
USD 0.01 per scan. Skipped unless `LLM_PROVIDER_MODE=live` and `GOOGLE_API_KEY` are set.
"""

from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.drafts.kinds import KINDS, DraftKind
from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.form_draft import FormDraftVisionReader, output_type_for, vision_input
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.google import GoogleProvider
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from evals.suites.low_cost.grade import decoding_schema_hash
from evals.suites.low_cost.samples import generate, render

pytestmark = pytest.mark.eval

TASK = "form_draft_vision"
RECORDED = Path(__file__).parent / "recorded" / "form_draft_vision.json"


async def test_record_form_draft_vision() -> None:
    key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if os.environ.get("LLM_PROVIDER_MODE") != "live" or not key:
        pytest.skip("recording needs LLM_PROVIDER_MODE=live and GOOGLE_API_KEY")
    cfg = get_router_config()
    spec = cfg.task(TASK)
    if spec.escalation is None:
        pytest.skip("form_draft_vision is not on a low-cost tier in tasks.yaml yet")
    primary = cfg.candidates(TASK)[0]
    assert cfg.models[primary].provider == "google"
    # Same task, no escalation, the primary alone: what the gate measures is the low-cost model.
    solo = spec.model_copy(update={"escalation": None, "primary": primary, "fallbacks": ()})
    bare = cfg.model_copy(update={"tasks": {**cfg.tasks, TASK: solo}})
    router = ModelRouter(
        bare,
        {"google": GoogleProvider.from_api_key(key)},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("5"), requests_per_minute=600
        ),
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    reader = FormDraftVisionReader(router)
    prompt = get_prompt_registry().get(TASK, spec.prompt_version)
    recorded: list[dict[str, Any]] = []
    total = Decimal(0)
    for sample in generate():
        pages = render(sample)
        kind = KINDS[DraftKind(sample.kind)]
        result = await reader.draft(
            ctx,
            vision_input(
                str(sample.document_id), list(enumerate(pages, start=1)), kind=sample.kind
            ),
            output_type=output_type_for(kind.read_paths(), [f"doc:{sample.document_id}"]),
            instruction=None,
            workflow="eval",
            node=sample.kind,
        )
        total += result.cost_usd
        recorded.append(
            {
                "id": sample.id,
                "kind": sample.kind,
                "status": result.status.value,
                "output": result.output.model_dump(mode="json") if result.output else None,
                "cost_usd": str(result.cost_usd),
            }
        )
    RECORDED.parent.mkdir(parents=True, exist_ok=True)
    RECORDED.write_text(
        json.dumps(
            {
                "decoding_schema_hash": decoding_schema_hash(),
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
