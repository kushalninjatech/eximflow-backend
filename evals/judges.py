"""The judge-family rule (plan §7, ADR 0210 §12, ADR 0013 amendment 1 §2).

A model may never grade output from its own family: a judge from the generator's family shares
its blind spots and prefers its own wording. The harness enforces it three times, so no suite can
get it wrong by omission:

1. **Before any call** (`check_judge`): the judge task must have a candidate of another family,
   and that family must have a key in this run. Otherwise `SameFamilyJudgeError`, no call made.
2. **At the call**: the router is asked with `exclude_family=<generator's family>`, so it skips
   every candidate of that family (`same_family`), whatever the task's own settings.
3. **After the call**: a verdict that still came from the generator's family (a router or config
   bug) is refused with `SameFamilyJudgeError`, never counted.

The judge may answer "unknown" (plan §7 "Graders"); that is the caller's schema to define.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from app.ai.router.config import RouterConfig
from app.ai.router.router import ModelRouter, RouterResult, RunContext
from app.clients.llm.base import LLMMessage
from app.core.ai_features import AIFeature
from app.core.tenancy import TenantContext


class SameFamilyJudgeError(ValueError):
    """A judge of the generator's own family was asked for, or answered."""


@dataclass(frozen=True, slots=True)
class Generated:
    """What a judge grades: the model that produced it (its family is excluded)."""

    model: str
    task: str | None = None


def family_of(config: RouterConfig, model_id: str) -> str:
    try:
        return config.family_of(model_id)
    except KeyError:
        raise SameFamilyJudgeError(
            f"unknown generator model {model_id!r}: its family can't be excluded"
        ) from None


def judge_families(config: RouterConfig, judge_task: str, generator_family: str) -> list[str]:
    """The families a judge task may answer from: its candidates' families minus the
    generator's, in candidate order."""
    out: list[str] = []
    for model in config.candidates(judge_task):
        family = config.family_of(model)
        if family != generator_family and family not in out:
            out.append(family)
    return out


def check_judge(
    config: RouterConfig,
    judge_task: str,
    generator_model: str,
    *,
    available: Collection[str] | None = None,
) -> str:
    """The generator's family, once the judge is known to have another family to answer from
    (and, when `available` is given, a key for it). Raises `SameFamilyJudgeError` otherwise."""
    generator_family = family_of(config, generator_model)
    others = judge_families(config, judge_task, generator_family)
    if not others:
        raise SameFamilyJudgeError(
            f"judge task {judge_task} has no candidate outside the generator's family "
            f"{generator_family!r}: a model may never grade its own family's output"
        )
    if available is not None and not set(others) & set(available):
        raise SameFamilyJudgeError(
            f"judge task {judge_task}: no key for a family other than {generator_family!r} "
            f"(candidates: {', '.join(others)})"
        )
    return generator_family


class JudgeHarness:
    """Asks a judge task to grade one generated output, never from the generator's family."""

    def __init__(self, router: ModelRouter, *, available: Collection[str] | None = None) -> None:
        self._router = router
        self._available = available

    async def judge[T: BaseModel](
        self,
        ctx: TenantContext,
        judge_task: str,
        *,
        generated: Generated,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        meta: RunContext,
        feature: AIFeature | None = None,
        prompt_vars: Mapping[str, str] | None = None,
    ) -> RouterResult[T]:
        config = self._router.config
        family = check_judge(config, judge_task, generated.model, available=self._available)
        result = await self._router.run(
            ctx,
            judge_task,
            messages=messages,
            output_type=output_type,
            meta=meta,
            prompt_vars=prompt_vars,
            feature=feature,
            exclude_family=family,
        )
        if result.model is not None and config.family_of(result.model) == family:
            raise SameFamilyJudgeError(
                f"judge task {judge_task} answered from {result.model} ({family}), the "
                "generator's family: the verdict is refused"
            )
        return result
