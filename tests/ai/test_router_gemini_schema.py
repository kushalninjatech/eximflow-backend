"""A Gemini answer that breaks a bound the decoding schema no longer carries (#625) takes the
router's existing path: validation retry, then one frontier escalation (ADR 0013 Amendment 2)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import EscalationSpec, RouterConfig, TierSpec
from app.ai.router.router import ModelRouter, RunContext
from app.ai.schemas.form_draft import FormDraft
from app.clients.llm.base import LLMMessage
from app.core.constants import ModelTier
from app.core.tenancy import TenantContext
from tests.ai.conftest import MakeHarness, spec, task
from tests.clients.test_llm_adapters import gemini_response, google_provider

TASK = "form_draft_vision"


def answer(evidence_count: int) -> dict[str, Any]:
    return {
        "fields": [
            {
                "path": "legal_name",
                "value": "Brightwater Trading Ltd.",
                "confidence": 0.95,
                "evidence": [{"source_ref": "doc:1", "page": 1, "quote": "Brightwater"}]
                * evidence_count,
                "reasoning": None,
            }
        ],
        "missing": [],
    }


def cfg() -> RouterConfig:
    t = task(
        tier=ModelTier.FAST,
        feature="form_drafts",
        prompt_version="v2",
        output_schema="form_draft.v1",
        temperature=None,
        escalation=EscalationSpec(
            tier=ModelTier.FRONTIER,
            cost_ceiling_usd=Decimal("1.00"),
            min_confidence=Decimal("0.7"),
            max_weak=2,
        ),
    )
    return RouterConfig(
        models={"g-1": spec("google"), "a-1": spec("anthropic")},
        tiers={
            ModelTier.DECIDE: TierSpec(primary="a-1"),
            ModelTier.FAST: TierSpec(primary="g-1"),
            ModelTier.FRONTIER: TierSpec(primary="a-1"),
        },
        tasks={TASK: t},
    )


async def test_too_long_array_from_gemini_is_retried_then_escalated(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    sent: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=gemini_response(json.dumps(answer(6))))  # max 5

    h = make_harness(cfg(), providers=("anthropic",))
    h.a.push(TASK, answer(1))
    router = ModelRouter(
        h.cfg,
        {"anthropic": h.a, "google": google_provider(handler)},
        prompts=get_prompt_registry(),
        recorder=h.recorder,
        budget=h.budget,
        tracer=h.tracer,
        health=h.health,
    )
    result = await router.run(
        tenant_a,
        TASK,
        messages=[LLMMessage.user("Quote from Brightwater Trading Ltd.")],
        output_type=FormDraft,
        meta=RunContext(workflow="drafts", node="vision"),
    )

    assert len(sent) == 2  # call + validation retry, both on Gemini
    schema = sent[0]["generationConfig"]["responseJsonSchema"]
    assert "maxItems" not in json.dumps(schema)
    assert result.ok
    assert result.model == "a-1"
    assert result.escalation is not None
    assert result.escalation.reason == "schema_failure"
    assert len(result.output.fields[0].evidence) == 1
