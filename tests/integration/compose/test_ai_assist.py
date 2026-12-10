"""The optional AI assist (ADR 0053): off by default; when on, its LC 45A quote is used only if it
occurs verbatim in the credit, and its variant only if we offered it."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.compose_assist import ComposeAssistReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.api import deps
from app.api.deps import base as deps_base  # #799: patch where the provider reads it
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.core.config import get_settings
from app.services.compose.agreement import extract_fields
from tests.ai.conftest import config, task
from tests.integration.compose.support import GENERATED, TEMPLATES, generate, post, world
from tests.integration.conftest import Workspace

QUOTE = "ACETONE 99.5 PCT MIN IN 160 KG DRUMS"


@pytest.fixture
def llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def app(app: FastAPI, llm: FakeLLMProvider, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    router = ModelRouter(
        config(compose_assist=task(output_schema="compose_assist.v1")),
        {"anthropic": llm},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(10), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
    )
    enabled = get_settings().model_copy(update={"ai_document_drafting_enabled": True})
    monkeypatch.setattr(deps_base, "get_settings", lambda: enabled)
    app.dependency_overrides[deps.get_compose_assist] = lambda: ComposeAssistReader(router)
    return app


def _reply(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "variant": "standard",
        "goods_description_quote": QUOTE,
        "explanation": "45A describes acetone in drums.",
        "conflicts": [],
        "confidence": 0.8,
    }
    base.update(kw)
    return base


async def _goods(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    html = (await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())).text
    return extract_fields(html)["goods.description"][0]


async def test_a_verbatim_quote_and_an_offered_variant_are_used(
    client: httpx.AsyncClient, ws: Workspace, llm: FakeLLMProvider
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    builtin = (await client.get(f"{TEMPLATES}/builtin", headers=ws.headers())).json()
    ci_source = next(b["source"] for b in builtin if b["document_type_code"] == "CI")
    lc_variant = await post(
        client,
        ws,
        TEMPLATES,
        {
            "document_type_code": "CI",
            "variant": "lc",
            "name": "LC invoice",
            "source": ci_source.replace("{{ t.ci.heading }}", "COMMERCIAL INVOICE (LC)"),
        },
    )
    llm.push("compose_assist", _reply(variant="lc", conflicts=["45A says drums of 160 kg"]))
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"], ai_assist=True)
    assert gen["template_id"] == lc_variant["id"]
    assert gen["ai_run_id"] is not None
    assert "suggested by AI" in gen["ai_explanation"]
    assert "45A says drums of 160 kg" in gen["ai_explanation"]
    assert await _goods(client, ws, gen) == QUOTE
    # The model saw the credit's text only inside a quarantined data block.
    [call] = llm.calls
    sent = "".join(getattr(p, "text", "") for m in call.request.messages for p in m.parts)
    assert "<<<UNTRUSTED_DATA id=" in sent
    assert 'source="lc_45a"' in sent


async def test_a_paraphrased_quote_or_unknown_variant_is_ignored(
    client: httpx.AsyncClient, ws: Workspace, llm: FakeLLMProvider
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    llm.push("compose_assist", _reply(variant="fancy", goods_description_quote="Acetone in drums"))
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"], ai_assist=True)
    assert gen["template_ref"].startswith("builtin:CI")
    assert "ignored" in gen["ai_explanation"]
    assert await _goods(client, ws, gen) == w.lc["goods_description"]  # type: ignore[index]


async def test_a_failed_assist_falls_back_to_master_data(
    client: httpx.AsyncClient, ws: Workspace, llm: FakeLLMProvider
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    llm.push("compose_assist", "not json", "still not json")
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"], ai_assist=True)
    assert gen["status"] == "proposed"
    assert "unavailable" in gen["ai_explanation"]
    assert await _goods(client, ws, gen) == w.lc["goods_description"]  # type: ignore[index]


async def test_without_the_request_flag_no_model_is_called(
    client: httpx.AsyncClient, ws: Workspace, llm: FakeLLMProvider
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["ai_run_id"] is None
    assert llm.calls == []
