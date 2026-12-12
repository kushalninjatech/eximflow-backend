"""`ModelRouter.plan_turn`: planner tasks only, tool-capable models only, recorded, redacted."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.ai.router.config import TaskSpec, TierSpec
from app.ai.router.router import Reason, RunContext
from app.clients.llm.base import LLMMessage, ProviderUnavailableError, ToolResultPart, ToolSpec
from app.clients.llm.fake import FakeReply
from app.core.constants import AIRunStatus, ModelTier
from app.core.tenancy import TenantContext
from tests.ai.conftest import MakeHarness, config, spec, task

META = RunContext(workflow="purser", node="planner")
TOOL = ToolSpec("search_shipments", "x", {"type": "object", "properties": {}})
VARS = {
    "company_name": "C",
    "today": "2026-12-01",
    "time_zone": "UTC",
    "user_name": "U",
    "user_role": "owner",
    "memories": "",
    "skill": "",
    "language_rule": "Answer in the language of the person's latest question. If the question doesn't show a language (for example it is only a reference, a number or a name), answer in English (en).",
}


def planner_task(**kw: object) -> TaskSpec:
    return task(
        mode="planner",
        output_schema=None,
        temperature=None,
        tier=ModelTier.FRONTIER,
        prompt_version="v1",
        **kw,
    )


def cfg(tools_on: tuple[str, ...] = ("a-1",)):  # type: ignore[no-untyped-def]
    base = config(purser_planner=planner_task(), intake_classify=task())
    models = {
        name: spec(m.provider, supports_tools=name in tools_on) for name, m in base.models.items()
    }
    return base.model_copy(
        update={
            "models": models,
            "tiers": {
                **base.tiers,
                ModelTier.FRONTIER: TierSpec(primary="a-1", fallbacks=("o-1", "g-1")),
            },
        }
    )


async def _drain(stream):  # type: ignore[no-untyped-def]
    return [t async for t in stream]


async def test_non_planner_tasks_cannot_take_tools(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    with pytest.raises(ValueError, match="not a planner task"):
        h.router.plan_turn(
            tenant_a, "intake_classify", messages=[], tools=[TOOL], tools_enabled=True, meta=META
        )


async def test_only_tool_capable_models_are_asked(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(tools_on=("g-1",)))
    h.g.push("purser_planner", FakeReply(output="hi", tool_calls=[("search_shipments", {})]))
    stream = h.router.plan_turn(
        tenant_a,
        "purser_planner",
        messages=[LLMMessage.user("q")],
        tools=[TOOL],
        tools_enabled=True,
        meta=META,
        prompt_vars=VARS,
    )
    assert await _drain(stream) == ["hi"]
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.SUCCEEDED
    assert stream.result.model == "g-1"
    assert [c.name for c in stream.result.tool_calls] == ["search_shipments"]
    assert h.a.calls == []
    assert h.o.calls == []
    finished = next(iter(h.recorder.finished.values()))
    assert finished.output == {"tool_calls": [{"name": "search_shipments"}]}


async def test_falls_back_before_the_first_token(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(tools_on=("a-1", "o-1")))
    h.a.push("purser_planner", ProviderUnavailableError("anthropic", "a-1", "down"))
    h.o.push("purser_planner", FakeReply(output="from o"))
    stream = h.router.plan_turn(
        tenant_a,
        "purser_planner",
        messages=[LLMMessage.user("q")],
        tools=[TOOL],
        tools_enabled=True,
        meta=META,
        prompt_vars=VARS,
    )
    assert await _drain(stream) == ["from o"]
    assert stream.result is not None
    assert stream.result.model == "o-1"


async def test_no_tool_capable_model_defers(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(tools_on=()))
    stream = h.router.plan_turn(
        tenant_a,
        "purser_planner",
        messages=[LLMMessage.user("q")],
        tools=[TOOL],
        tools_enabled=True,
        meta=META,
        prompt_vars=VARS,
    )
    await _drain(stream)
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.DEFERRED
    assert stream.result.reason == Reason.PROVIDERS_UNAVAILABLE


async def test_budget_exhausted_defers(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness(cfg(), daily_budget=Decimal("0"))
    stream = h.router.plan_turn(
        tenant_a,
        "purser_planner",
        messages=[LLMMessage.user("q")],
        tools=[TOOL],
        tools_enabled=True,
        meta=META,
        prompt_vars=VARS,
    )
    await _drain(stream)
    assert stream.result is not None
    assert stream.result.reason == Reason.BUDGET_EXHAUSTED


async def test_tool_results_are_redacted_before_the_model(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.a.push("purser_planner", FakeReply(output="ok"))
    msg = LLMMessage("user", (ToolResultPart("c1", "IBAN DE89370400440532013000 for payment"),))
    stream = h.router.plan_turn(
        tenant_a,
        "purser_planner",
        messages=[LLMMessage.user("q"), msg],
        tools=[TOOL],
        tools_enabled=False,
        meta=META,
        prompt_vars=VARS,
    )
    await _drain(stream)
    sent = h.a.calls[0].request.messages[1].parts[0]
    assert isinstance(sent, ToolResultPart)
    assert "DE89370400440532013000" not in sent.content
    assert stream.result is not None
    assert stream.result.redactions


def test_real_config_routes_the_planner_to_claude_only() -> None:
    from app.ai.router.config import load_router_config

    real = load_router_config()
    candidates = [m for m in real.candidates("purser_planner") if real.models[m].supports_tools]
    assert candidates == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert real.task("purser_planner").tier is ModelTier.FRONTIER
