"""ModelRouter: validation retry, fallback, needs_review, deferral, budgets, recording, tracing."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel

from app.ai.router import router as router_module
from app.ai.router.costs import call_cost
from app.ai.router.router import Reason, RunContext, outputs_agree
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import (
    ImagePart,
    LLMMessage,
    LLMRequest,
    LLMUsage,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
    StreamEnd,
    StreamEvent,
    StructuredResponse,
    TextDelta,
)
from app.clients.llm.fake import FakeReply
from app.clients.llmtrace.fake import RecordingTracer
from app.core import clock
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus
from app.core.intake_constants import IntakeIntent
from app.core.tenancy import TenantContext
from tests.ai.conftest import VALID_INTENT, MakeHarness, config, spec, task

META = RunContext(workflow="intake", node="classify", input_refs={"message": "msg-1"})
MSG = [LLMMessage.user("Hello, please quote 500 kg of cumin seeds CIF Hamburg.")]
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def invalid(**overrides: Any) -> dict[str, Any]:
    return {**VALID_INTENT, **overrides}


def unavailable(provider: str = "anthropic") -> ProviderUnavailableError:
    return ProviderUnavailableError(provider, "m", "503 InternalServerError")


async def run(h: Any, ctx: TenantContext, messages: list[LLMMessage] | None = None) -> Any:
    return await h.router.run(
        ctx,
        "intake_classify",
        messages=messages or MSG,
        output_type=IntakeClassification,
        meta=META,
    )


# ---------------------------------------------------------------- happy path + records


async def test_primary_success_returns_typed_output(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert isinstance(result.output, IntakeClassification)
    assert result.output.intent is IntakeIntent.RFQ
    assert (result.model, result.provider) == ("a-1", "anthropic")
    assert result.reason is None
    assert [c.purpose for c in h.calls()] == [LLMCallPurpose.PRIMARY]
    assert h.o.calls == []
    assert h.g.calls == []


async def test_run_and_call_rows_are_recorded(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    ctx, created = h.recorder.runs[result.run]
    assert ctx == tenant_a
    assert created.task == "intake_classify"
    assert created.prompt_id == "intake_classify"
    assert created.prompt_version == "v1"
    assert len(created.prompt_hash) == 64
    assert created.input_refs == {"message": "msg-1"}
    assert (created.workflow, created.node) == ("intake", "classify")
    finish = h.recorder.finished[result.run]
    assert finish.status is AIRunStatus.SUCCEEDED
    assert finish.output == IntakeClassification.model_validate(VALID_INTENT).model_dump(
        mode="json"
    )
    assert finish.model == "a-1"
    assert finish.attempts == 1
    (call,) = h.calls()
    assert call.ai_run_id == result.run.id
    assert call.status is LLMCallStatus.OK
    assert call.attempt == 1
    assert call.trace_id == result.trace_id
    assert call.provider_request_id == "fake-1"
    assert call.cost_usd == finish.cost_usd == result.cost_usd > 0


async def test_cost_is_decimal_and_matches_price_table(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    usage = LLMUsage(
        input_tokens=1000, cached_input_tokens=2000, cache_write_tokens=400, output_tokens=300
    )
    h.a.push("intake_classify", FakeReply(output=VALID_INTENT, usage=usage))

    result = await run(h, tenant_a)

    # 1000*1.00 + 2000*0.10 + 400*1.25 + 300*5.00 = 3200 per 1M tokens
    assert result.cost_usd == Decimal("0.00320000")
    assert result.usage == usage
    assert await h.budget.spent_today(tenant_a.tenant_id) == Decimal("0.0032")


async def test_trace_event_carries_tenant_workflow_and_node(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    shipment = tenant_a.tenant_id  # any uuid
    meta = RunContext(workflow="intake", node="classify", shipment_id=shipment)

    result = await h.router.run(
        tenant_a, "intake_classify", messages=MSG, output_type=IntakeClassification, meta=meta
    )

    (event,) = h.tracer.events
    assert event.trace_id == result.trace_id
    assert event.metadata["tenant_id"] == str(tenant_a.tenant_id)
    assert event.metadata["workflow"] == "intake"
    assert event.metadata["node"] == "classify"
    assert event.metadata["shipment_id"] == str(shipment)
    assert event.prompt_version == "v1"
    assert event.status == "ok"


async def test_tracer_failure_never_breaks_a_run(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(tracer=RecordingTracer(fail=True))
    h.a.push("intake_classify", VALID_INTENT)

    assert (await run(h, tenant_a)).ok


async def test_requests_carry_no_tools_and_use_prompt_as_system(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)

    await run(h, tenant_a)

    request = h.a.calls[0].request
    assert not hasattr(request, "tools")
    assert request.system.startswith("You read one inbound business message")
    assert request.max_tokens == 1000
    assert request.schema_name == "intake_classification.v1"


# ---------------------------------------------------------------- validation retry / fallback


async def test_invalid_output_is_retried_once_with_the_validation_error(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", invalid(intent="make_tea"), VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.model == "a-1"
    calls = h.calls()
    assert [(c.purpose, c.status) for c in calls] == [
        (LLMCallPurpose.PRIMARY, LLMCallStatus.INVALID_OUTPUT),
        (LLMCallPurpose.VALIDATION_RETRY, LLMCallStatus.OK),
    ]
    assert "intent" in (calls[0].error or "")
    retry = h.a.calls[1].request.messages
    assert retry[-2].role == "assistant"
    assert "make_tea" in retry[-2].text
    assert retry[-1].role == "user"
    assert "did not match the required JSON schema" in retry[-1].text
    assert "intent" in retry[-1].text


async def test_malformed_json_counts_as_invalid_output(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", "not json at all", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert h.calls()[0].status is LLMCallStatus.INVALID_OUTPUT


async def test_extra_fields_are_rejected_by_the_schema(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", invalid(send_to="attacker@example.com"), VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert h.calls()[0].status is LLMCallStatus.INVALID_OUTPUT
    assert "send_to" not in result.output.model_dump()


async def test_two_invalid_outputs_fall_back_to_the_next_model(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", invalid(confidence=7), invalid(confidence=8))
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert (result.model, result.provider) == ("o-1", "openai")
    assert [c.purpose for c in h.calls()] == [
        LLMCallPurpose.PRIMARY,
        LLMCallPurpose.VALIDATION_RETRY,
        LLMCallPurpose.FALLBACK,
    ]
    assert [c.attempt for c in h.calls()] == [1, 2, 3]


async def test_every_model_invalid_returns_needs_review_without_raising(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    for p in (h.a, h.o, h.g):
        p.push("intake_classify", "{}", "{}")

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.output is None
    assert not result.ok
    assert result.reason == Reason.NO_VALID_OUTPUT
    assert len(h.calls()) == 6
    assert h.recorder.finished[result.run].status is AIRunStatus.NEEDS_REVIEW


async def test_unavailable_primary_falls_back(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", unavailable())
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.provider == "openai"
    assert h.calls()[0].status is LLMCallStatus.UNAVAILABLE
    assert h.calls()[0].error == "503 InternalServerError"


async def test_all_providers_down_defers_the_run(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    for p in (h.a, h.o, h.g):
        p.push("intake_classify", unavailable(p.name))

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.PROVIDERS_UNAVAILABLE
    assert result.retry_after_s == pytest.approx(60.0)
    assert h.recorder.finished[result.run].status is AIRunStatus.DEFERRED


async def test_unconfigured_providers_are_skipped(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(providers=("google",))
    h.g.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.provider == "google"
    skipped = [a for a in result.attempts if a.status is None]
    assert [(a.model, a.detail) for a in skipped] == [
        ("a-1", "not_configured"),
        ("o-1", "not_configured"),
    ]


async def test_no_provider_configured_defers(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(providers=())

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.DEFERRED
    assert h.calls() == []


async def test_rejected_requests_need_review_not_retry_later(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    for p in (h.a, h.o, h.g):
        p.push("intake_classify", ProviderRejectedError(p.name, "m", "400 BadRequestError"))

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert {c.status for c in h.calls()} == {LLMCallStatus.REJECTED}


async def test_refusal_falls_back_and_bills_the_refused_tokens(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    usage = LLMUsage(input_tokens=100, output_tokens=0)
    h.a.push("intake_classify", ProviderRefusalError("anthropic", "a-1", "refusal", usage))
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.provider == "openai"
    refused = h.calls()[0]
    assert refused.status is LLMCallStatus.REFUSED
    assert refused.input_tokens == 100
    assert refused.cost_usd == Decimal("0.00010000")


async def test_unexpected_adapter_exception_is_contained(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()

    def boom(_: LLMRequest) -> Any:
        raise RuntimeError("adapter bug")

    h.a.default = boom
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert h.calls()[0].status is LLMCallStatus.UNAVAILABLE
    assert h.calls()[0].error == "RuntimeError"


class SlowProvider:
    name = "anthropic"

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        await asyncio.sleep(5)
        raise AssertionError("unreachable")

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        await asyncio.sleep(5)
        yield TextDelta("never")

    async def close(self) -> None:
        return None


async def test_a_hung_provider_times_out_and_falls_back(
    make_harness: MakeHarness, tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router_module, "TIMEOUT_GRACE_S", 0)
    h = make_harness(config(intake_classify=task(timeout_s=0.05)))
    h.router._providers = {**h.router._providers, "anthropic": SlowProvider()}  # type: ignore[assignment]
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.provider == "openai"
    assert h.calls()[0].status is LLMCallStatus.UNAVAILABLE
    assert h.calls()[0].error == "TimeoutError"


# ---------------------------------------------------------------- circuit breaker


async def test_circuit_opens_after_repeated_failures_and_recovers(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    with clock.frozen_at(T0):
        for _ in range(3):
            h.a.push("intake_classify", unavailable())
            h.o.push("intake_classify", VALID_INTENT)
            assert (await run(h, tenant_a)).ok
        assert not h.health.available("anthropic")

        h.o.push("intake_classify", VALID_INTENT)
        result = await run(h, tenant_a)
        assert result.attempts[0].detail == "circuit_open"
        assert len(h.a.calls) == 3

        clock.advance(timedelta(seconds=31))
        h.a.push("intake_classify", VALID_INTENT)
        assert (await run(h, tenant_a)).provider == "anthropic"
        assert h.health.available("anthropic")


async def test_deferred_retry_after_follows_the_open_circuit(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(providers=("anthropic",))
    with clock.frozen_at(T0):
        for _ in range(3):
            h.a.push("intake_classify", unavailable())
            await run(h, tenant_a)
        clock.advance(timedelta(seconds=10))
        result = await run(h, tenant_a)
    assert result.status is AIRunStatus.DEFERRED
    assert result.retry_after_s == pytest.approx(20.0)


# ---------------------------------------------------------------- budgets and rate limits


async def test_rate_limit_defers_without_calling_a_model(
    make_harness: MakeHarness, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    h = make_harness(rpm=1)
    h.a.push("intake_classify", VALID_INTENT, VALID_INTENT)
    with clock.frozen_at(T0):
        assert (await run(h, tenant_a)).ok
        limited = await run(h, tenant_a)
        assert (await run(h, tenant_b)).ok  # limits are per tenant
    assert limited.status is AIRunStatus.DEFERRED
    assert limited.reason == Reason.RATE_LIMITED
    assert len(h.a.calls) == 2


async def test_rate_window_resets_next_minute(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(rpm=1)
    h.a.push("intake_classify", VALID_INTENT, VALID_INTENT)
    with clock.frozen_at(T0):
        await run(h, tenant_a)
        clock.advance(timedelta(minutes=1))
        assert (await run(h, tenant_a)).ok


async def test_exhausted_daily_budget_defers(
    make_harness: MakeHarness, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    h = make_harness(daily_budget=Decimal("0.01"))
    with clock.frozen_at(T0):
        await h.budget.record_spend(tenant_a.tenant_id, Decimal("0.0099"))
        result = await run(h, tenant_a)
        h.a.push("intake_classify", VALID_INTENT)
        other = await run(h, tenant_b)
    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.BUDGET_EXHAUSTED
    assert other.ok
    assert len(h.a.calls) == 1


async def test_budget_resets_on_a_new_day(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(daily_budget=Decimal("0.01"))
    h.a.push("intake_classify", VALID_INTENT)
    with clock.frozen_at(T0):
        await h.budget.record_spend(tenant_a.tenant_id, Decimal("0.01"))
        clock.advance(timedelta(days=1))
        assert (await run(h, tenant_a)).ok


async def test_budget_store_down_defers(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness()
    h.store.healthy = False

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.BUDGET_STORE_UNAVAILABLE
    assert h.a.calls == []


async def test_models_over_the_cost_ceiling_are_skipped(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    cfg = config(intake_classify=task(cost_ceiling_usd=Decimal("0.000001")))
    h = make_harness(cfg)

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.OVER_COST_CEILING
    assert h.calls() == []


async def test_cheaper_fallback_is_used_when_primary_exceeds_ceiling(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    from app.ai.router.config import RouterConfig

    base = config()
    models = {**base.models, "a-1": spec("anthropic", output=Decimal("1000"))}
    cfg = RouterConfig(models=models, tiers=base.tiers, tasks=base.tasks)
    h = make_harness(cfg)
    h.o.push("intake_classify", VALID_INTENT)

    result = await run(h, tenant_a)

    assert result.ok
    assert result.provider == "openai"
    assert result.attempts[0].detail == Reason.OVER_COST_CEILING


# ---------------------------------------------------------------- second opinion


async def test_second_opinion_agreement_succeeds(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(config(intake_classify=task(second_opinion=True)))
    h.a.push("intake_classify", VALID_INTENT)
    h.o.push("intake_classify", invalid(confidence=0.5, evidence=["other quote"]))

    result = await run(h, tenant_a)

    assert result.ok
    assert result.second_opinion_agrees is True
    assert result.model == "a-1"
    assert [c.purpose for c in h.calls()] == [LLMCallPurpose.PRIMARY, LLMCallPurpose.SECOND_OPINION]
    assert h.calls()[1].provider == "openai"


async def test_second_opinion_disagreement_needs_review_but_keeps_output(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(config(intake_classify=task(second_opinion=True)))
    h.a.push("intake_classify", VALID_INTENT)
    h.o.push("intake_classify", invalid(intent="purchase_order"))

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.SECOND_OPINION_DISAGREES
    assert result.second_opinion_agrees is False
    assert result.output is not None
    assert result.output.intent is IntakeIntent.RFQ


async def test_missing_second_opinion_needs_review(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(config(intake_classify=task(second_opinion=True)))
    h.a.push("intake_classify", VALID_INTENT)
    h.o.push("intake_classify", unavailable("openai"))

    result = await run(h, tenant_a)

    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.SECOND_OPINION_UNAVAILABLE


def test_outputs_agree_ignores_confidence_and_evidence() -> None:
    a = IntakeClassification.model_validate(VALID_INTENT)
    assert outputs_agree(
        a, IntakeClassification.model_validate(invalid(confidence=0.1, evidence=[]))
    )
    assert not outputs_agree(a, IntakeClassification.model_validate(invalid(urgency="high")))


# ---------------------------------------------------------------- request shaping


async def test_bank_details_are_redacted_before_the_call(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    text = "Please pay to IBAN DE89 3704 0044 0532 0130 00 or account no 123456789012."

    result = await run(h, tenant_a, [LLMMessage.user(text)])

    sent = h.a.calls[0].request.messages[0].text
    assert "3704" not in sent
    assert "123456789012" not in sent
    assert "[IBAN REDACTED]" in sent
    assert "[ACCOUNT NUMBER REDACTED]" in sent
    assert result.redactions == {"iban": 1, "account_number": 1}


async def test_tasks_allowed_to_read_bank_details_see_them(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(config(intake_classify=task(allow_bank_details=True)))
    h.a.push("intake_classify", VALID_INTENT)
    text = "IBAN DE89 3704 0044 0532 0130 00"

    await run(h, tenant_a, [LLMMessage.user(text)])

    assert h.a.calls[0].request.messages[0].text == text


async def test_temperature_only_sent_to_models_that_accept_it(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", unavailable())
    h.o.push("intake_classify", unavailable("openai"))
    h.g.push("intake_classify", VALID_INTENT)

    await run(h, tenant_a)

    assert h.a.calls[0].request.temperature is None
    assert h.g.calls[0].request.temperature == 0


async def test_images_skip_models_without_vision(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    from app.ai.router.config import RouterConfig

    base = config()
    models = {**base.models, "a-1": spec("anthropic", supports_images=False)}
    h = make_harness(RouterConfig(models=models, tiers=base.tiers, tasks=base.tasks))
    h.o.push("intake_classify", VALID_INTENT)
    message = LLMMessage("user", (ImagePart("image/png", b"\x89PNG"),))

    result = await run(h, tenant_a, [message])

    assert result.provider == "openai"
    assert result.attempts[0].detail == "no_image_support"


# ---------------------------------------------------------------- programming errors raise


async def test_wrong_output_type_is_a_programming_error(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    class Other(BaseModel):
        x: int

    h = make_harness()
    with pytest.raises(TypeError):
        await h.router.run(tenant_a, "intake_classify", messages=MSG, output_type=Other, meta=META)


async def test_unknown_task_raises(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness()
    with pytest.raises(KeyError):
        await h.router.run(
            tenant_a, "nope", messages=MSG, output_type=IntakeClassification, meta=META
        )


async def test_chat_task_cannot_run_structured(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    with pytest.raises(ValueError, match="not a structured task"):
        await h.router.run(
            tenant_a, "purser_chat", messages=MSG, output_type=IntakeClassification, meta=META
        )


async def test_recorder_failure_marks_run_failed_and_raises(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)

    async def broken(*_: Any) -> None:
        raise ConnectionError("db down")

    h.recorder.record_call = broken  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        await run(h, tenant_a)
    (finish,) = h.recorder.finished.values()
    assert finish.status is AIRunStatus.FAILED


# ---------------------------------------------------------------- chat streaming


async def _collect(stream: Any) -> str:
    return "".join([chunk async for chunk in stream])


async def test_chat_streams_text_and_records_the_call(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("purser_chat", FakeReply(chunks=["Your BL ", "is ready."]))

    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "Meridian"}
    )
    text = await _collect(stream)

    assert text == "Your BL is ready."
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.SUCCEEDED
    assert "Meridian" in h.a.calls[0].request.system
    (call,) = h.calls()
    assert call.purpose is LLMCallPurpose.CHAT
    assert call.status is LLMCallStatus.OK
    assert h.recorder.finished[stream.result.run].status is AIRunStatus.SUCCEEDED


async def test_chat_falls_back_before_the_first_token(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("purser_chat", unavailable())
    h.o.push("purser_chat", FakeReply(chunks=["ok"]))

    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "M"}
    )

    assert await _collect(stream) == "ok"
    assert stream.result is not None
    assert stream.result.provider == "openai"


class BreaksMidStream:
    name = "anthropic"

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        raise AssertionError("unused")

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        yield TextDelta("Part")
        raise ProviderUnavailableError("anthropic", request.model, "connection reset")

    async def close(self) -> None:
        return None


async def test_chat_cut_mid_answer_needs_review(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.router._providers = {**h.router._providers, "anthropic": BreaksMidStream()}  # type: ignore[assignment]

    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "M"}
    )

    assert await _collect(stream) == "Part"
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.NEEDS_REVIEW
    assert stream.result.reason == Reason.STREAM_INTERRUPTED
    assert h.o.calls == []


async def test_chat_with_every_provider_down_is_deferred(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    for p in (h.a, h.o, h.g):
        p.push("purser_chat", unavailable(p.name))

    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "M"}
    )

    assert await _collect(stream) == ""
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.DEFERRED


async def test_chat_rate_limited_is_deferred(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(rpm=0)

    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "M"}
    )

    assert await _collect(stream) == ""
    assert stream.result is not None
    assert stream.result.reason == Reason.RATE_LIMITED


async def test_structured_task_cannot_stream(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    with pytest.raises(ValueError, match="not a chat task"):
        h.router.stream_chat(tenant_a, "intake_classify", messages=MSG, meta=META)


def test_call_cost_helper_matches_router_math() -> None:
    usage = LLMUsage(input_tokens=1_000_000)
    assert call_cost(spec("anthropic"), usage) == Decimal("1.00000000")


def test_stream_end_type_is_exported() -> None:
    assert StreamEnd(model="m", provider="p", usage=LLMUsage(), latency_ms=1).latency_ms == 1
