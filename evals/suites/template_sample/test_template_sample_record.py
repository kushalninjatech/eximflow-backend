"""Record `template_from_sample` answers of the low-cost primary on the 27 sample formats (#683).

Run by hand by the owner or orchestrator, once per model, prompt or sample change, with the
owner's local key (never committed):

    LLM_PROVIDER_MODE=live GOOGLE_API_KEY=... uv run pytest -q -p no:cacheprovider \
        evals/suites/template_sample/test_template_sample_record.py -m eval

It builds the real router with live providers and a config copy where `template_from_sample` is
the low-cost route of `route.py` with no escalation and its primary as the only candidate (so the
recording can be made before the switch), runs every sample through #662's real input builders
(page images for PDFs and scans, `template_sample_sources` text blocks for Excel and Word) and
`TemplateSampleReader`, and writes `recorded/template_from_sample.json`: each raw answer with its
model and cost, plus the hashes the replay test checks. It also prints what #662's checks would
drop. `test_template_sample_replay.py` grades it offline. Skipped unless `LLM_PROVIDER_MODE=live`
and `GOOGLE_API_KEY` are set.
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
from app.ai.readers.base import ReaderInput
from app.ai.readers.template_sample import TemplateSampleReader, text_input, vision_input
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.google import GoogleProvider
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.services.template_sample_checks import NoValidBlockError, sanitise
from app.services.template_sample_sources import docx_blocks, xlsx_blocks
from evals.suites.template_sample.grade import allow_list_hash, decoding_schema_hash
from evals.suites.template_sample.route import TASK, low_cost_config
from evals.suites.template_sample.samples import Sample, generate, pdf_pages, render, samples_hash

pytestmark = pytest.mark.eval

RECORDED = Path(__file__).parent / "recorded" / "template_from_sample.json"
SKIP_REASON = "recording needs LLM_PROVIDER_MODE=live and GOOGLE_API_KEY"


def live_key() -> str | None:
    """The Google key when a live recording may run, else None (the test skips)."""
    key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if os.environ.get("LLM_PROVIDER_MODE") != "live" or not key:
        return None
    return key


def reader_input(sample: Sample) -> ReaderInput:
    """The sample as #662's service hands it to the reader."""
    data, _mime = render(sample)
    doc_id, doc_type = str(sample.document_id), sample.doc_type.value
    match sample.delivery:
        case "pdf":
            pages = pdf_pages(data)
            return vision_input(doc_id, list(enumerate(pages, 1)), document_type=doc_type)
        case "scan":
            return vision_input(doc_id, [(1, data)], document_type=doc_type)
        case "xlsx":
            return text_input(doc_id, xlsx_blocks(data), document_type=doc_type)
        case "docx":
            return text_input(doc_id, docx_blocks(data), document_type=doc_type)


def _removed(output: Any) -> int | None:
    """Items #662's checks drop (key not allowed); None when no block survives."""
    try:
        _layout, unmapped = sanitise(output)
    except NoValidBlockError:
        return None
    return sum(1 for u in unmapped if u.reason == "key_not_allowed")


async def test_record_template_from_sample() -> None:
    key = live_key()
    if key is None:
        pytest.skip(SKIP_REASON)
    cfg = low_cost_config(get_router_config())
    spec = cfg.task(TASK)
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
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=600
        ),
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    reader = TemplateSampleReader(router)
    prompt = get_prompt_registry().get(TASK, spec.prompt_version)
    recorded: list[dict[str, Any]] = []
    total = Decimal(0)
    for sample in generate():
        result = await reader.draft(ctx, reader_input(sample), node=sample.doc_type.value)
        total += result.cost_usd
        recorded.append(
            {
                "sample_id": sample.id,
                "model": result.model or primary,
                "status": result.status.value,
                "escalated": result.escalation is not None,
                "output": result.output.model_dump(mode="json") if result.output else None,
                "removed_by_checks": _removed(result.output) if result.output else None,
                "cost_usd": str(result.cost_usd),
            }
        )
    RECORDED.parent.mkdir(parents=True, exist_ok=True)
    RECORDED.write_text(
        json.dumps(
            {
                "model": primary,
                "prompt_version": spec.prompt_version,
                "prompt_hash": prompt.content_hash,
                "allow_list_hash": allow_list_hash(),
                "decoding_schema_hash": decoding_schema_hash(),
                "samples_hash": samples_hash(),
                "recorded_at": clock.now().isoformat(),
                "samples": recorded,
            },
            indent=1,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n",
        "utf-8",
    )
    failed = sum(1 for r in recorded if r["output"] is None)
    print(f"recorded {len(recorded)} samples on {primary}: cost USD {total}, failed {failed}")  # noqa: T201
