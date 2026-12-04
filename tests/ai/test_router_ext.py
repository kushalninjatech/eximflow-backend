"""Router extensions on the synchronous paths (ADR 0013 amendment, AG1.5): cell regions, model
families (judges and second opinions), the caller's feature for shared tasks, and per-call
`Literal` selector schemas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.ai.router.router import Reason, RunContext
from app.ai.router.selector import narrow_choices
from app.ai.schemas import OUTPUT_SCHEMAS
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import LLMMessage, ProviderUnavailableError
from app.core.ai_features import AIFeature
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from tests.ai.conftest import VALID_INTENT, chat_task, task
from tests.ai.router_ext_support import EXTRA_PROMPTS, ExtHarness, ext_config, make_ext
from tests.ai_switches import StubFeatures

META = RunContext(workflow="intake", node="classify")
MSG = [LLMMessage.user("Please quote 500 kg of cumin seeds CIF Hamburg.")]


async def classify(
    h: ExtHarness, ctx: TenantContext, task_name: str = "intake_classify", **kw: Any
) -> Any:
    return await h.router.run(
        ctx, task_name, messages=MSG, output_type=IntakeClassification, meta=META, **kw
    )


def skips(result: Any) -> list[tuple[str, str | None]]:
    return [(a.model, a.detail) for a in result.attempts if a.status is None]


# ================================================================ regions


async def test_candidate_outside_the_cells_regions_is_skipped_with_the_reason(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    # Cell "eu": a-1 is global-only, o-1 processes in the EU.
    h = make_ext(tmp_path, regions=("eu",))
    h.o.push("intake_classify", VALID_INTENT)
    result = await classify(h, tenant_a)
    assert result.ok
    assert result.model == "o-1"
    assert skips(result)[0] == ("a-1", Reason.REGION_NOT_ALLOWED)
    assert h.a.calls == []
    assert [c.model for c in h.calls()] == ["o-1"]


async def test_no_candidate_in_the_cells_regions_needs_review_and_calls_nothing(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("jp",))
    result = await classify(h, tenant_a)
    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.REGION_NOT_ALLOWED
    assert h.provider_calls() == 0
    assert {d for _, d in skips(result)} == {Reason.REGION_NOT_ALLOWED}
    (finish,) = h.recorder.finished.values()
    assert finish.status is AIRunStatus.NEEDS_REVIEW
    assert finish.reason == Reason.REGION_NOT_ALLOWED


async def test_global_models_are_admitted_only_when_the_cell_lists_global(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("in", "global"))
    h.a.push("intake_classify", VALID_INTENT)
    assert (await classify(h, tenant_a)).model == "a-1"


async def test_no_cell_regions_means_no_residency_restriction(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=())
    h.a.push("intake_classify", VALID_INTENT)
    result = await classify(h, tenant_a)
    assert result.model == "a-1"
    assert skips(result) == []


async def test_region_skip_and_unavailable_provider_still_defers(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    # a-1 outside the region; o-1 and g-1 down: providers may come back, so the run is deferred.
    h = make_ext(tmp_path, regions=("eu", "in"))
    h.o.push("intake_classify", ProviderUnavailableError("openai", "o-1", "503"))
    h.g.push("intake_classify", ProviderUnavailableError("google", "g-1", "503"))
    result = await classify(h, tenant_a)
    assert result.status is AIRunStatus.DEFERRED
    assert result.reason == Reason.PROVIDERS_UNAVAILABLE


async def test_region_and_cost_ceiling_together_need_review_as_no_eligible_model(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    from decimal import Decimal

    cfg = ext_config(intake_classify=task(cost_ceiling_usd=Decimal("0.000001")))
    h = make_ext(tmp_path, cfg, regions=("eu",))
    result = await classify(h, tenant_a)
    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.NO_ELIGIBLE_MODEL


async def test_chat_respects_the_cells_regions(tmp_path: Path, tenant_a: TenantContext) -> None:
    cfg = ext_config(purser_chat=chat_task(feature="purser"))
    h = make_ext(tmp_path, cfg, regions=("jp",))
    stream = h.router.stream_chat(
        tenant_a, "purser_chat", messages=MSG, meta=META, prompt_vars={"company_name": "Acme"}
    )
    assert [chunk async for chunk in stream] == []
    assert stream.result is not None
    assert stream.result.status is AIRunStatus.NEEDS_REVIEW
    assert stream.result.reason == Reason.REGION_NOT_ALLOWED
    assert h.provider_calls() == 0


# ================================================================ families


async def test_judge_task_refuses_a_call_without_the_generators_family(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="same-family judge is refused"):
        await classify(h, tenant_a, "judge_intent", feature=AIFeature.SMART_INBOX)
    assert h.recorder.runs == {}
    assert h.provider_calls() == 0


async def test_same_family_judge_is_skipped_and_another_family_judges(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.o.push("judge_intent", VALID_INTENT)
    result = await classify(
        h, tenant_a, "judge_intent", feature=AIFeature.SMART_INBOX, exclude_family="anthropic"
    )
    assert result.ok
    assert result.model == "o-1"
    assert skips(result) == [("a-1", Reason.SAME_FAMILY)]
    assert h.a.calls == []


async def test_only_same_family_candidates_need_review_and_call_nothing(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    cfg = ext_config(intake_classify=task(primary="a-1", fallbacks=()))
    h = make_ext(tmp_path, cfg)
    result = await classify(h, tenant_a, exclude_family="anthropic")
    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.reason == Reason.SAME_FAMILY
    assert skips(result) == [("a-1", Reason.SAME_FAMILY)]
    assert h.provider_calls() == 0


async def test_unknown_family_is_a_programming_error(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="unknown model family"):
        await classify(h, tenant_a, exclude_family="antropic")


async def test_any_structured_task_may_exclude_a_family(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.o.push("intake_classify", VALID_INTENT)
    result = await classify(h, tenant_a, exclude_family="anthropic")
    assert result.model == "o-1"


async def test_second_opinion_after_a_fallback_comes_from_a_third_family(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    cfg = ext_config(intake_classify=task(second_opinion=True))
    h = make_ext(tmp_path, cfg)
    h.a.push("intake_classify", ProviderUnavailableError("anthropic", "a-1", "503"))
    h.o.push("intake_classify", VALID_INTENT)  # the answer comes from openai
    h.a.push("intake_classify", ProviderUnavailableError("anthropic", "a-1", "503"))
    result = await classify(h, tenant_a)
    second = [c for c in h.calls() if c.purpose is LLMCallPurpose.SECOND_OPINION]
    # The configured second opinion (o-1, first non-anthropic) would have judged itself.
    assert [c.model for c in second] == ["a-1"]
    assert all(c.model != "o-1" for c in second)
    assert result.reason == Reason.SECOND_OPINION_UNAVAILABLE


# ================================================================ caller's feature


async def test_shared_task_runs_under_the_callers_feature(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    features = StubFeatures()
    h = make_ext(tmp_path, features=features)
    h.o.push("judge_intent", VALID_INTENT)
    result = await classify(
        h, tenant_a, "judge_intent", feature=AIFeature.DOCUMENT_READING, exclude_family="anthropic"
    )
    assert result.ok
    assert features.asked == [AIFeature.DOCUMENT_READING]


async def test_shared_task_is_refused_when_the_callers_feature_is_off(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, features=StubFeatures(off={AIFeature.DOCUMENT_READING}))
    with pytest.raises(AIFeatureDisabledError) as caught:
        await classify(
            h,
            tenant_a,
            "judge_intent",
            feature=AIFeature.DOCUMENT_READING,
            exclude_family="anthropic",
        )
    assert caught.value.feature == "document_reading"
    assert h.provider_calls() == 0
    assert h.recorder.runs == {}


async def test_shared_task_without_a_feature_is_refused(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="caller's feature"):
        await classify(h, tenant_a, "judge_intent", exclude_family="anthropic")
    assert h.recorder.runs == {}


async def test_fixed_task_refuses_another_feature(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="runs under smart_inbox"):
        await classify(h, tenant_a, feature=AIFeature.PURSER)
    assert h.router.resolve_feature("intake_classify", AIFeature.SMART_INBOX) is (
        AIFeature.SMART_INBOX
    )


# ================================================================ selectors


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(max_length=64)
    reason_code: str


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected: list[Pick] = Field(max_length=3)
    note: str = Field(default="", max_length=500)


@pytest.fixture
def selection_task(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setitem(OUTPUT_SCHEMAS, "test_selection.v1", Selection)
    monkeypatch.setitem(EXTRA_PROMPTS, "pick_next", ("test_selection.v1", "Pick next steps."))
    return "pick_next"


def selection_config() -> Any:
    return ext_config(pick_next=task(output_schema="test_selection.v1"))


async def test_selector_output_inside_the_offered_ids_succeeds(
    tmp_path: Path, tenant_a: TenantContext, selection_task: str
) -> None:
    h = make_ext(tmp_path, selection_config())
    h.a.push(selection_task, {"selected": [{"candidate_id": "c-2", "reason_code": "due"}]})
    output_type = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    result = await h.router.run(
        tenant_a, selection_task, messages=MSG, output_type=output_type, meta=META
    )
    assert result.ok
    assert isinstance(result.output, Selection)
    assert result.output.selected[0].candidate_id == "c-2"
    # The provider was told the exact ids (constrained decoding where it supports it).
    (call,) = h.a.calls
    assert call.output_type == "Selection"


async def test_selector_id_outside_the_offered_set_fails_validation(
    tmp_path: Path, tenant_a: TenantContext, selection_task: str
) -> None:
    h = make_ext(tmp_path, selection_config(), providers=("anthropic",))
    invented = {"selected": [{"candidate_id": "send-money", "reason_code": "x"}]}
    h.a.push(selection_task, invented, invented)
    output_type = narrow_choices(Selection, {"selected.candidate_id": ["c-1", "c-2"]})
    result = await h.router.run(
        tenant_a, selection_task, messages=MSG, output_type=output_type, meta=META
    )
    assert result.status is AIRunStatus.NEEDS_REVIEW
    assert result.output is None
    assert result.reason == Reason.NO_VALID_OUTPUT
    statuses = [c.status for c in h.calls()]
    assert statuses == [LLMCallStatus.INVALID_OUTPUT, LLMCallStatus.INVALID_OUTPUT]
    first_error = h.calls()[0].error
    assert first_error is not None
    assert "literal_error" in first_error


async def test_router_refuses_a_type_unrelated_to_the_tasks_schema(
    tmp_path: Path, tenant_a: TenantContext, selection_task: str
) -> None:
    h = make_ext(tmp_path, selection_config())
    with pytest.raises(TypeError, match=r"produces test_selection\.v1"):
        await h.router.run(
            tenant_a, selection_task, messages=MSG, output_type=IntakeClassification, meta=META
        )
