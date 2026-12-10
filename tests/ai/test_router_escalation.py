"""Low-cost routing with one frontier escalation (#615, ADR 0013 Amendment 2)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from opentelemetry import metrics as otel_metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from pydantic import BaseModel

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.config import EscalationSpec, RouterConfig, TaskSpec, TierSpec, get_router_config
from app.ai.router.costs import estimate_max_cost
from app.ai.router.escalation import answered, decide
from app.ai.router.router import ModelRouter, Reason, RunContext
from app.ai.schemas.document_extraction import DocumentReading
from app.ai.schemas.form_draft import FormDraft
from app.ai.schemas.hs_suggestions import HsSuggestions
from app.clients.llm.base import (
    ImagePart,
    LLMMessage,
    ProviderRejectedError,
    ProviderUnavailableError,
)
from app.core import metrics
from app.core.ai_features import AIFeature
from app.core.constants import AIRunStatus, LLMCallPurpose, ModelTier
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from tests.ai.conftest import Harness, MakeHarness, config, spec, task
from tests.ai_switches import StubFeatures

TASK = "form_draft_vision"
META = RunContext(workflow="drafts", node="vision", input_refs={"item_0": "sha256:abc"})
MSG = [LLMMessage.user("Quote request from Brightwater Trading Ltd.")]
ESC = EscalationSpec(
    tier=ModelTier.FRONTIER,
    cost_ceiling_usd=Decimal("1.00"),
    min_confidence=Decimal("0.7"),
    max_weak=2,
)


def field(path: str, confidence: float, value: str | None = "x") -> dict[str, Any]:
    return {
        "path": path,
        "value": value,
        "confidence": confidence,
        "evidence": [{"source_ref": "doc:1", "page": 1, "quote": "Brightwater"}],
    }


def draft(*fields: dict[str, Any]) -> dict[str, Any]:
    return {"fields": list(fields), "missing": []}


GOOD = draft(field("legal_name", 0.95), field("website", 0.9))
WEAK = draft(field("a", 0.5), field("b", 0.5), field("c", 0.5), field("d", 0.9))


def cfg(escalation: EscalationSpec | None = ESC, **kw: Any) -> RouterConfig:
    base = config()
    t = task(
        tier=ModelTier.FAST,
        feature="form_drafts",
        prompt_version="v2",
        output_schema="form_draft.v1",
        temperature=None,
        escalation=escalation,
        **kw,
    )
    return RouterConfig(
        models={"g-1": spec("google"), "o-1": spec("openai"), "a-1": spec("anthropic")},
        tiers={
            ModelTier.DECIDE: base.tiers[ModelTier.DECIDE],
            ModelTier.FAST: TierSpec(primary="g-1", fallbacks=("o-1",)),
            ModelTier.FRONTIER: TierSpec(primary="a-1"),
        },
        tasks={TASK: t},
    )


async def run(h: Harness | ModelRouter, ctx: TenantContext, **kw: Any) -> Any:
    router = h.router if isinstance(h, Harness) else h
    return await router.run(ctx, TASK, messages=MSG, output_type=FormDraft, meta=META, **kw)


def rows(h: Harness) -> list[Any]:
    return [run for _, run in sorted(h.recorder.runs.values(), key=lambda x: x[1].created_at)]


# ---------------------------------------------------------------- AC1 config


def test_config_parses_escalation() -> None:
    c = get_router_config()
    assert c.task("hs_suggest").escalation == EscalationSpec(
        tier=ModelTier.FRONTIER,
        cost_ceiling_usd=Decimal("0.30"),
        min_confidence=Decimal("0.6"),
        max_weak=0,
        required=("suggestion",),
    )


@pytest.mark.parametrize("case", ["mode", "tier", "shared_model", "schema", "second_opinion"])
def test_config_refuses_bad_escalation(case: str) -> None:
    good = cfg()
    data = good.tasks[TASK].model_dump()
    tiers = dict(good.tiers)
    if case == "mode":
        data.update(mode="batch")
    elif case == "tier":
        tiers.pop(ModelTier.FRONTIER)
    elif case == "shared_model":
        tiers[ModelTier.FRONTIER] = TierSpec(primary="a-1", fallbacks=("g-1",))
    elif case == "schema":
        data.update(output_schema="intake_classification.v1")
    else:
        data.update(second_opinion=True)
    with pytest.raises(ValueError, match=TASK):
        RouterConfig(
            models=dict(good.models),
            tiers=tiers,
            tasks={TASK: type(good.tasks[TASK]).model_validate(data)},
        )


# ---------------------------------------------------------------- AC2/AC3 routing


def test_low_cost_routing_as_decided() -> None:
    c = get_router_config()
    t = c.task("hs_suggest")
    assert t.tier is ModelTier.FAST
    assert c.candidates("hs_suggest") == ["gemini-3.5-flash-lite", "gpt-6-luna", "claude-haiku-5-5"]
    assert t.cost_ceiling_usd == Decimal("0.05")
    assert t.allow_bank_details is False
    assert t.escalation is not None
    assert (t.escalation.cost_ceiling_usd, t.escalation.min_confidence, t.escalation.max_weak) == (
        Decimal("0.30"),
        Decimal("0.6"),
        0,
    )


def test_form_draft_vision_is_switched() -> None:
    """#625: the Google adapter sends a schema Gemini accepts and the recorded gate passed."""
    c = get_router_config()
    t = c.task("form_draft_vision")
    assert t.tier is ModelTier.FAST
    assert c.candidates("form_draft_vision") == [
        "gemini-3.5-flash-lite",
        "gpt-6-luna",
        "claude-haiku-5-5",
    ]
    assert t.cost_ceiling_usd == Decimal("0.15")
    assert t.escalation == EscalationSpec(
        tier=ModelTier.FRONTIER,
        cost_ceiling_usd=Decimal("1.00"),
        min_confidence=Decimal("0.7"),
        max_weak=2,
    )


def test_document_fields_vision_is_not_switched_yet() -> None:
    """No recorded gate for document_reading.v1 yet (ADR 0013 Amendment 2): stays on frontier."""
    c = get_router_config()
    t = c.task("document_fields_vision")
    assert t.tier is ModelTier.FRONTIER
    assert t.escalation is None
    assert t.cost_ceiling_usd == Decimal("2.00")
    assert c.candidates("document_fields_vision")[0] == "claude-opus-5-5"


def test_untouched_tasks_have_no_escalation() -> None:
    c = get_router_config()
    moved = {
        "hs_suggest",
        "form_draft_vision",
        "onboarding_read",
        "onboarding_read_vision",
    }  # + #687
    for name, t in c.tasks.items():
        if name not in moved:
            assert t.escalation is None, name
    assert c.candidates("document_fields_second_opinion")[0] == "gpt-6.2-astra"
    assert c.task("document_fields_second_opinion").cost_ceiling_usd == Decimal("2.00")
    assert c.task("document_fields_second_opinion").tier is ModelTier.FRONTIER
    for name in ("purser_planner", "purser_chat"):
        assert c.task(name).tier is ModelTier.FRONTIER, name
        assert c.candidates(name)[0].startswith("claude-"), name


def _worst(c: RouterConfig, model: str, t: TaskSpec, chars: int, images: int) -> Decimal:
    return estimate_max_cost(
        c.models[model], input_chars=chars, images=images, max_tokens=t.token_limit
    )


def test_ceilings_admit_low_cost_and_frontier_candidates() -> None:
    c = get_router_config()
    for name in ("hs_suggest", "form_draft_vision"):
        t = c.task(name)
        esc = t.escalation
        assert esc is not None
        chars, images = (4_000, 0) if name == "hs_suggest" else (20_000, 10)

        for m in c.candidates(name):
            assert _worst(c, m, t, chars, images) <= t.cost_ceiling_usd, (name, m)
        for m in c.escalation_candidates(name):
            assert _worst(c, m, t, chars, images) <= esc.cost_ceiling_usd, (name, m)
        if name != "hs_suggest":
            # hs_suggest: Opus' worst case (0.0490) is just under the decided 0.05 ceiling; Opus
            # is still never a low-cost candidate (asserted above), so it cannot be reached.
            assert _worst(c, "claude-opus-5-5", t, chars, images) > t.cost_ceiling_usd, name
        assert "claude-opus-5-5" not in c.candidates(name)


# ---------------------------------------------------------------- AC4 schema failure


async def test_schema_failure_escalates_once_to_frontier(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, "not json", "still not json")
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    assert result.ok
    assert result.model == "a-1"
    assert result.escalation is not None
    assert result.escalation.reason == "schema_failure"
    assert result.escalation.used is True
    assert h.o.calls == []  # no cheap fallback after the primary answered
    assert len(h.g.calls) == 2  # call + validation retry
    assert len(h.a.calls) == 1


async def test_both_runs_are_recorded_and_linked(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, "bad", "bad")
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    low, high = rows(h)
    assert (low.tier, high.tier) == ("fast", "frontier")
    lo_fin, hi_fin = h.recorder.finished[low.ref], h.recorder.finished[high.ref]
    assert lo_fin.status is AIRunStatus.NEEDS_REVIEW
    assert lo_fin.reason == Reason.NO_VALID_OUTPUT
    assert hi_fin.status is AIRunStatus.SUCCEEDED
    assert high.input_refs["escalated_from"] == str(low.id)
    assert high.input_refs["escalation_reason"] == "schema_failure"
    assert high.input_refs["item_0"] == "sha256:abc"
    assert "escalated_from" not in low.input_refs
    assert result.escalation is not None
    assert result.escalation.low_cost_run == low.ref
    assert result.escalation.frontier_run == high.ref
    purposes = [c.purpose for c in h.calls()]
    assert purposes == [
        LLMCallPurpose.PRIMARY,
        LLMCallPurpose.VALIDATION_RETRY,
        LLMCallPurpose.PRIMARY,
    ]


async def test_unavailable_low_cost_models_escalate(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, ProviderUnavailableError("google", "g-1", "503"))
    h.o.push(TASK, ProviderUnavailableError("openai", "o-1", "503"))
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    assert len(h.g.calls) == 1
    assert len(h.o.calls) == 1  # each low-cost candidate was tried
    assert result.escalation is not None
    assert result.escalation.reason == "unavailable"
    assert result.model == "a-1"
    low, high = rows(h)
    assert h.recorder.finished[low.ref].status is AIRunStatus.DEFERRED
    assert high.input_refs["escalation_reason"] == "unavailable"


async def test_rejected_primary_falls_back_to_next_low_cost_model(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, ProviderRejectedError("google", "g-1", "400"))
    h.o.push(TASK, GOOD)
    result = await run(h, tenant_a)
    assert result.model == "o-1"
    assert result.escalation is None
    assert h.a.calls == []


# ---------------------------------------------------------------- AC5 decide


def _hs(*confidences: float) -> HsSuggestions:
    return HsSuggestions.model_validate(
        {
            "suggestions": [
                {"code": "090930", "reason": "cumin", "confidence": c, "quote": None}
                for c in confidences
            ]
        }
    )


def _reading() -> DocumentReading:
    def fr(key: str, c: float) -> dict[str, Any]:
        return {"key": key, "value": "v", "quote": "q", "page": 1, "confidence": c}

    return DocumentReading.model_validate(
        {
            "fields": [fr("invoice.number", 0.9)],
            "rows": [
                {"table": "line", "row": 0, "cells": [fr("line.qty", 0.4), fr("line.desc", 0.95)]}
            ],
            "contains_instructions_to_ai": False,
        }
    )


def test_document_reading_cells_are_counted_per_row() -> None:
    def cell(key: str, c: float) -> dict[str, Any]:
        return {"key": key, "value": "v", "quote": "q", "page": 1, "confidence": c}

    reading = DocumentReading.model_validate(
        {
            "fields": [cell("invoice.number", 0.9)],
            "rows": [
                {"table": "line", "row": 0, "cells": [cell("line.qty", 0.95)]},
                {"table": "line", "row": 1, "cells": [cell("line.qty", 0.3)]},
            ],
            "contains_instructions_to_ai": False,
        }
    )
    assert answered(reading) == {
        "invoice.number": 0.9,
        "line.0.line.qty": 0.95,
        "line.1.line.qty": 0.3,
    }
    strict = ESC.model_copy(update={"max_weak": 0})
    assert decide(strict, reading) == "low_confidence"  # the weak row is not hidden by the good one
    assert decide(ESC.model_copy(update={"max_weak": 1}), reading) is None


@pytest.mark.parametrize(
    ("output", "spec_", "required", "answers", "reason"),
    [
        (
            FormDraft.model_validate(
                draft(
                    field("legal_name", 0.95),
                    field("website", 0.55),
                    field("country", 0.62),
                    field("email_domains.0", 0.65),
                    field("display_name", 0.1, value=None),
                )
            ),
            ESC,
            (),
            {"legal_name": 0.95, "website": 0.55, "country": 0.62, "email_domains.0": 0.65},
            "low_confidence",
        ),
        (
            FormDraft.model_validate(
                draft(field("legal_name", 0.95), field("website", 0.55), field("country", 0.62))
            ),
            ESC,
            (),
            {"legal_name": 0.95, "website": 0.55, "country": 0.62},
            None,
        ),
        (FormDraft.model_validate({"fields": [], "missing": ["x"]}), ESC, (), {}, "empty_output"),
        (
            _reading(),
            ESC.model_copy(update={"max_weak": 0}),
            (),
            {"invoice.number": 0.9, "line.0.line.qty": 0.4, "line.0.line.desc": 0.95},
            "low_confidence",
        ),
        (
            _reading(),
            ESC.model_copy(update={"max_weak": 1}),
            (),
            {"invoice.number": 0.9, "line.0.line.qty": 0.4, "line.0.line.desc": 0.95},
            None,
        ),
        (
            _hs(),
            ESC.model_copy(update={"max_weak": 0, "required": ("suggestion",)}),
            (),
            {},
            "empty_output",
        ),
        (
            _hs(0.55),
            ESC.model_copy(update={"max_weak": 0, "min_confidence": Decimal("0.6")}),
            (),
            {"suggestion": 0.55},
            "low_confidence",
        ),
        (
            _hs(0.4, 0.82),
            ESC.model_copy(update={"max_weak": 0, "min_confidence": Decimal("0.6")}),
            (),
            {"suggestion": 0.82},
            None,
        ),
    ],
)
def test_decide_per_schema(
    output: BaseModel,
    spec_: EscalationSpec,
    required: tuple[str, ...],
    answers: dict[str, float],
    reason: str | None,
) -> None:
    assert answered(output) == answers
    assert decide(spec_, output, required) == reason


async def test_low_confidence_escalates(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK)
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    low, _ = rows(h)
    fin = h.recorder.finished[low.ref]
    assert (fin.status, fin.reason) == (AIRunStatus.SUCCEEDED, "escalated:low_confidence")
    assert result.escalation is not None
    assert result.escalation.reason == "low_confidence"
    assert result.model == "a-1"


async def test_at_max_weak_no_escalation(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, draft(field("a", 0.5), field("b", 0.5), field("c", 0.9)))
    result = await run(h, tenant_a)
    assert result.ok
    assert result.escalation is None
    assert h.a.calls == []
    assert len(h.recorder.runs) == 1


async def test_empty_output_escalates(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, {"fields": [], "missing": ["legal_name"]})
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    assert result.escalation is not None
    assert result.escalation.reason == "empty_output"
    low, _ = rows(h)
    assert h.recorder.finished[low.ref].reason == "escalated:empty_output"


async def test_required_keys_count_when_missing(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(ESC.model_copy(update={"max_weak": 0})))
    h.g.push(TASK, draft(field("legal_name", 0.95)), draft(field("legal_name", 0.95)))
    h.a.push(TASK, GOOD)
    ok = await run(h, tenant_a)
    assert ok.escalation is None  # nothing weak
    result = await run(h, tenant_a, required=["country"])
    assert result.escalation is not None
    assert result.escalation.reason == "low_confidence"


# ---------------------------------------------------------------- AC6 limits


async def test_never_escalates_twice(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK)
    h.a.push(TASK, WEAK)  # the escalation output is weak too: final
    result = await run(h, tenant_a)
    assert len(h.recorder.runs) == 2
    assert len(h.a.calls) == 1
    assert result.ok
    assert result.escalation is not None
    assert result.escalation.used is True
    # An invalid frontier answer is final as well.
    h2 = make_harness(cfg())
    h2.g.push(TASK, "bad", "bad")
    h2.a.push(TASK, "bad", "bad")
    r2 = await run(h2, tenant_a)
    assert len(h2.recorder.runs) == 2
    assert r2.status is AIRunStatus.NEEDS_REVIEW


async def test_failed_escalation_keeps_the_low_cost_answer(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK)
    h.a.push(TASK, ProviderUnavailableError("anthropic", "a-1", "503"))
    result = await run(h, tenant_a)
    assert result.ok
    assert result.model == "g-1"
    assert result.escalation is not None
    assert result.escalation.used is False
    _, high = rows(h)
    assert h.recorder.finished[high.ref].status is AIRunStatus.DEFERRED
    # Nothing at all on the frontier side and a failed low-cost run: the escalation result returns.
    h2 = make_harness(cfg(), providers=("google", "openai"))
    h2.g.push(TASK, "bad", "bad")
    r2 = await run(h2, tenant_a)
    assert r2.status is AIRunStatus.DEFERRED
    assert r2.escalation is not None
    assert r2.escalation.used is True


async def test_rate_limited_low_cost_run_does_not_escalate(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(), rpm=1)
    h.g.push(TASK, GOOD)
    first = await run(h, tenant_a)
    assert first.ok
    second = await run(h, tenant_a)
    assert second.status is AIRunStatus.DEFERRED
    assert second.reason == Reason.RATE_LIMITED
    assert second.escalation is None
    assert len(h.recorder.runs) == 2


async def test_budget_exhausted_does_not_escalate(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg(), daily_budget=Decimal("0.00000001"))
    h.g.push(TASK, WEAK)
    result = await run(h, tenant_a)
    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.BUDGET_EXHAUSTED
    assert result.escalation is None
    assert len(h.recorder.runs) == 1
    assert all(not p.calls for p in h.providers.values())


async def test_budget_store_unavailable_does_not_escalate(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.store.healthy = False
    result = await run(h, tenant_a)
    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.BUDGET_STORE_UNAVAILABLE
    assert result.escalation is None
    assert len(h.recorder.runs) == 1


async def test_cost_is_the_sum_of_both_runs(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK)
    h.a.push(TASK, GOOD)
    result = await run(h, tenant_a)
    low, high = rows(h)
    lo, hi = h.recorder.finished[low.ref], h.recorder.finished[high.ref]
    assert lo.cost_usd > 0
    assert hi.cost_usd > 0
    assert result.cost_usd == lo.cost_usd + hi.cost_usd
    assert result.usage.output_tokens == lo.output_tokens + hi.output_tokens
    assert [a.model for a in result.attempts if a.status is not None] == ["g-1", "a-1"]


@pytest.fixture
def reader() -> Iterator[InMemoryMetricReader]:
    memory = InMemoryMetricReader()
    metrics.use_meter_provider(MeterProvider(metric_readers=[memory]))
    yield memory
    metrics.use_meter_provider(otel_metrics.get_meter_provider())


async def test_escalation_metric_counts_task_and_reason(
    make_harness: MakeHarness, tenant_a: TenantContext, reader: InMemoryMetricReader
) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK, GOOD)
    h.a.push(TASK, GOOD)
    await run(h, tenant_a)
    await run(h, tenant_a)  # no escalation: not counted
    data = reader.get_metrics_data()
    assert data is not None
    points = [
        p
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for m in sm.metrics
        if m.name == "eximflow.ai.escalations"
        for p in m.data.data_points
    ]
    assert len(points) == 1
    assert points[0].value == 1
    assert dict(points[0].attributes) == {"task": TASK, "reason": "low_confidence"}


async def test_ai_off_starts_no_escalation(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(cfg())
    router = ModelRouter(
        h.cfg,
        dict(h.providers),
        prompts=get_prompt_registry(),
        recorder=h.recorder,
        budget=h.budget,
        features=StubFeatures(off={AIFeature.FORM_DRAFTS}),
    )
    with pytest.raises(AIFeatureDisabledError):
        await run(router, tenant_a)
    assert h.recorder.runs == {}
    assert all(not p.calls for p in h.providers.values())


async def test_images_pass_to_both_runs(make_harness: MakeHarness, tenant_a: TenantContext) -> None:
    h = make_harness(cfg())
    h.g.push(TASK, WEAK)
    h.a.push(TASK, GOOD)
    msgs = [LLMMessage("user", (ImagePart("image/png", b"\x89PNG"),))]
    await h.router.run(tenant_a, TASK, messages=msgs, output_type=FormDraft, meta=META)
    assert h.g.calls[0].request.messages == h.a.calls[0].request.messages
