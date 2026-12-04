"""The judge-family rule in the eval harness (plan §7): a model never grades output from its own
family. Refused before any call when the judge has no other family (or no key for one), enforced
at the call with the router's `exclude_family`, and checked again on the verdict."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import SecretStr

from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter, Reason, RouterResult, RunContext
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import LLMMessage
from app.core.ai_features import AIFeature
from app.core.config import Settings
from app.core.constants import AIRunStatus
from app.core.tenancy import TenantContext
from app.schemas.ai_run import AIRunRef
from evals.families import (
    configured_providers,
    families_with_keys,
    missing_families_reason,
    real_models_allowed,
)
from evals.judges import Generated, JudgeHarness, SameFamilyJudgeError, check_judge, judge_families
from tests.ai.conftest import VALID_INTENT, task
from tests.ai.router_ext_support import ExtHarness, ext_config, make_ext

META = RunContext(workflow="eval", node="judge")
MSG = [LLMMessage.user("Grade this classification of an RFQ for cumin seeds.")]


async def judge(
    h: ExtHarness, ctx: TenantContext, task_name: str, generator: str, **kw: Any
) -> Any:
    harness = JudgeHarness(h.router, available=kw.pop("available", None))
    return await harness.judge(
        ctx,
        task_name,
        generated=Generated(model=generator),
        messages=MSG,
        output_type=IntakeClassification,
        meta=META,
        **kw,
    )


async def test_a_judge_with_only_the_generators_family_is_refused_before_any_call(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    cfg = ext_config(judge_same=task(primary="a-1", fallbacks=()))
    h = make_ext(tmp_path, cfg)
    with pytest.raises(SameFamilyJudgeError, match="never grade its own family"):
        await judge(h, tenant_a, "judge_same", "a-1")
    assert h.provider_calls() == 0
    assert h.recorder.runs == {}


async def test_another_family_judges_and_the_generators_is_skipped(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.o.push("judge_intent", VALID_INTENT)
    result = await judge(h, tenant_a, "judge_intent", "a-1", feature=AIFeature.SMART_INBOX)
    assert result.ok
    assert result.model == "o-1"
    assert h.a.calls == []
    assert [(a.model, a.detail) for a in result.attempts if a.status is None] == [
        ("a-1", Reason.SAME_FAMILY)
    ]


async def test_the_harness_excludes_the_family_even_when_the_task_does_not_ask(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    """`intake_classify` isn't marked `exclude_family`; as a judge it still never answers from
    the generator's family."""
    h = make_ext(tmp_path)
    h.o.push("intake_classify", VALID_INTENT)
    result = await judge(h, tenant_a, "intake_classify", "a-1")
    assert result.model == "o-1"
    assert h.a.calls == []


async def test_a_generator_from_a_fallback_family_is_judged_by_another(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("judge_intent", VALID_INTENT)
    result = await judge(h, tenant_a, "judge_intent", "o-1", feature=AIFeature.SMART_INBOX)
    assert result.model == "a-1"
    assert h.o.calls == []


async def test_no_key_for_another_family_is_refused_before_any_call(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(SameFamilyJudgeError, match="no key for a family other than 'anthropic'"):
        await judge(
            h,
            tenant_a,
            "judge_intent",
            "a-1",
            feature=AIFeature.SMART_INBOX,
            available={"anthropic"},
        )
    assert h.provider_calls() == 0


async def test_an_unknown_generator_cannot_be_judged(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(SameFamilyJudgeError, match="unknown generator model"):
        await judge(h, tenant_a, "judge_intent", "mystery-model", feature=AIFeature.SMART_INBOX)
    assert h.provider_calls() == 0


class SameFamilyRouter:
    """A router that (wrongly) answers from the generator's family: the harness must refuse
    the verdict instead of counting it."""

    def __init__(self, real: ModelRouter) -> None:
        self.config = real.config
        self.asked: list[str | None] = []

    async def run(self, ctx: TenantContext, task_name: str, **kw: Any) -> RouterResult[Any]:
        self.asked.append(kw.get("exclude_family"))
        return RouterResult(
            status=AIRunStatus.SUCCEEDED,
            output=IntakeClassification.model_validate(VALID_INTENT),
            run=AIRunRef(id=uuid.uuid4(), created_at=datetime(2026, 12, 2, tzinfo=UTC)),
            trace_id="t",
            task=task_name,
            prompt_version="v1",
            model="a-1",
            provider="anthropic",
        )


async def test_a_verdict_from_the_generators_family_is_refused(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    stub = SameFamilyRouter(h.router)
    harness = JudgeHarness(cast(ModelRouter, stub))
    with pytest.raises(SameFamilyJudgeError, match="verdict is refused"):
        await harness.judge(
            tenant_a,
            "judge_intent",
            generated=Generated(model="a-1"),
            messages=MSG,
            output_type=IntakeClassification,
            meta=META,
            feature=AIFeature.SMART_INBOX,
        )
    assert stub.asked == ["anthropic"]  # it was told to exclude the family


def test_judge_families_in_candidate_order() -> None:
    cfg = ext_config()
    assert judge_families(cfg, "judge_intent", "anthropic") == ["openai", "google"]
    assert judge_families(cfg, "judge_intent", "openai") == ["anthropic", "google"]
    assert check_judge(cfg, "judge_intent", "g-1", available={"anthropic"}) == "google"


def test_every_judge_task_in_tasks_yaml_has_a_second_family() -> None:
    cfg = get_router_config()
    for name, spec in cfg.tasks.items():
        if not spec.exclude_family:
            continue
        for model in cfg.candidates(name):
            assert check_judge(cfg, name, model)  # raises when a family has no other


# ---------------------------------------------------------------- families with keys


def test_families_come_from_keys_and_jev_never_counts() -> None:
    settings = Settings(
        llm_provider_mode="live",
        anthropic_api_key=SecretStr("sk-test-not-a-key"),
        openai_api_key=None,
        google_api_key=SecretStr("  "),
        jev_api_key=SecretStr("jev-test-not-a-key"),
    )
    providers = configured_providers(settings)
    assert providers == {"anthropic", "jev"}
    families = families_with_keys(get_router_config(), providers)
    assert families == {"anthropic"}
    assert not real_models_allowed(families)
    assert real_models_allowed({"anthropic", "google"})
    assert missing_families_reason(families) == (
        "real-model evals need API keys for 2 model families (have: anthropic)"
    )
    assert "have: none" in missing_families_reason(set())
