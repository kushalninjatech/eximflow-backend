"""The model router's AI-switch backstop (ADR 0080): a task whose feature is off never reaches a
provider and leaves no `ai_runs` row; with the feature on the same call goes through."""

from __future__ import annotations

from typing import Any

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import get_router_config
from app.ai.router.recording import FeatureGate
from app.ai.router.router import ModelRouter, RunContext
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import LLMMessage
from app.clients.llm.fake import FakeReply
from app.core.ai_features import AIFeature
from app.core.exceptions import AIFeatureDisabledError
from app.core.shadow import ShadowJob, shadow_scope
from app.core.tenancy import TenantContext
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import VALID_INTENT, Harness, MakeHarness, chat_task, config, task
from tests.ai_switches import StubFeatures

META = RunContext(workflow="intake", node="classify")
MSG = [LLMMessage.user("Please quote 500 kg of cumin seeds CIF Hamburg.")]


def gated(h: Harness, features: StubFeatures) -> ModelRouter:
    return ModelRouter(
        h.cfg,
        dict(h.providers),
        prompts=get_prompt_registry(),
        recorder=h.recorder,
        budget=h.budget,
        tracer=h.tracer,
        health=h.health,
        features=features,
    )


def provider_calls(h: Harness) -> int:
    return sum(len(p.calls) for p in h.providers.values())


async def run(router: ModelRouter, ctx: TenantContext) -> Any:
    return await router.run(
        ctx, "intake_classify", messages=MSG, output_type=IntakeClassification, meta=META
    )


async def test_structured_task_is_refused_before_any_call_when_its_feature_is_off(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    router = gated(h, StubFeatures(off={AIFeature.SMART_INBOX}))
    with pytest.raises(AIFeatureDisabledError) as caught:
        await run(router, tenant_a)
    assert caught.value.details is not None
    assert caught.value.details["code"] == "ai_feature_disabled"
    assert caught.value.details["feature"] == "smart_inbox"
    assert provider_calls(h) == 0
    assert h.recorder.runs == {}


async def test_structured_task_runs_when_its_feature_is_on(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    features = StubFeatures(off={AIFeature.PURSER})  # another feature off changes nothing
    result = await run(gated(h, features), tenant_a)
    assert result.ok
    assert provider_calls(h) == 1
    assert features.asked == [AIFeature.SMART_INBOX]


async def test_chat_stream_is_refused_when_purser_is_off(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(
        config(intake_classify=task(), purser_chat=chat_task(feature=AIFeature.PURSER))
    )
    h.a.push("purser_chat", FakeReply(chunks=["hello"]))
    router = gated(h, StubFeatures(off={AIFeature.PURSER}))
    stream = router.stream_chat(tenant_a, "purser_chat", messages=MSG, meta=META)
    with pytest.raises(AIFeatureDisabledError):
        _ = [chunk async for chunk in stream]
    assert provider_calls(h) == 0
    assert h.recorder.runs == {}


async def test_router_without_a_gate_does_not_check(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    assert (await run(h.router, tenant_a)).ok


def test_every_production_task_names_its_ai_feature() -> None:
    cfg = get_router_config()
    assert cfg.tasks
    for name, spec in cfg.tasks.items():
        # A shared task (a judge) takes the switch of the feature that calls it, on every call.
        assert isinstance(spec.feature, AIFeature) or spec.feature_from_caller, name
    by_feature = {t.feature for t in cfg.tasks.values() if t.feature is not None}
    # Every model-calling feature is governed by at least one task.
    assert {
        AIFeature.SMART_INBOX,
        AIFeature.DOCUMENT_READING,
        AIFeature.DOCUMENT_CHECK,
        AIFeature.DOCUMENT_DRAFTING,
        AIFeature.FREIGHT_QUOTES,
        AIFeature.COLLECTIONS,
        AIFeature.PURSER,
        AIFeature.IMPORT_MAPPING,
        AIFeature.LIVE_TRACKING,
    } <= by_feature


def test_ai_run_service_is_the_production_routers_gate() -> None:
    def scope(ctx: TenantContext) -> Any:  # never entered
        raise AssertionError

    assert isinstance(AIRunService(scope), FeatureGate)


async def test_ai_run_service_skips_the_database_when_the_deployment_has_it_off(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("AI_ENABLED", "false")
    get_settings.cache_clear()
    try:

        def scope(ctx: TenantContext) -> Any:
            raise AssertionError("no query when the deployment has AI off")

        d = await AIRunService(scope).feature_decision(tenant_a, AIFeature.PURSER)
        assert not d.enabled
        assert d.reason.value == "ai_off_for_deployment"
    finally:
        monkeypatch.delenv("AI_ENABLED")
        get_settings.cache_clear()


# ---------------------------------------------------------------- shadow mode (ADR 0212)


async def test_shadow_mode_refuses_a_call_outside_a_shadow_scope(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    """A code path that is not shadow-aware fails closed: no call, no `ai_runs` row."""
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    router = gated(h, StubFeatures(shadow={AIFeature.SMART_INBOX}))
    with pytest.raises(AIFeatureDisabledError) as caught:
        await run(router, tenant_a)
    assert caught.value.details is not None
    assert caught.value.details["reason"] == "shadow_for_workspace"
    assert provider_calls(h) == 0
    assert h.recorder.runs == {}


async def test_shadow_mode_allows_a_call_inside_its_own_scope_only(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    router = gated(h, StubFeatures(shadow={AIFeature.SMART_INBOX}))
    with shadow_scope(ShadowJob.DOCUMENT_READING), pytest.raises(AIFeatureDisabledError):
        await run(router, tenant_a)  # another feature's scope does not count
    with shadow_scope(ShadowJob.INTAKE_INTENT):
        result = await run(router, tenant_a)
    assert result.ok
    assert provider_calls(h) == 1


async def test_a_scope_never_turns_on_a_feature_that_is_off(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    router = gated(h, StubFeatures(off={AIFeature.SMART_INBOX}))
    with shadow_scope(ShadowJob.INTAKE_INTENT), pytest.raises(AIFeatureDisabledError):
        await run(router, tenant_a)
    assert provider_calls(h) == 0
