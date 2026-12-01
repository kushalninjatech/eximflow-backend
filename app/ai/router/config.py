"""Typed view of `tasks.yaml`: model price table, tier defaults and per-task routing."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.ai_features import AIFeature
from app.core.constants import ModelTier

TASKS_FILE = Path(__file__).resolve().parent / "tasks.yaml"
MILLION = Decimal(1_000_000)


class ModelSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    input: Decimal = Field(ge=0)
    cached_input: Decimal = Field(ge=0)
    cache_write: Decimal = Field(ge=0)
    output: Decimal = Field(ge=0)
    supports_temperature: bool = False
    supports_images: bool = True
    # Native tool use through our adapter (`LLMProvider.stream_turn`); planner tasks only.
    supports_tools: bool = False
    price_verified: bool = True
    notes: str | None = None


class TierSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    primary: str
    fallbacks: tuple[str, ...] = ()


class TaskSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tier: ModelTier
    # The AI switch that governs this task (ADR 0080): while it is off, no call is made.
    feature: AIFeature
    # `planner`: Purser's tool loop (ADR 0058); only models with `supports_tools` are candidates.
    mode: Literal["structured", "chat", "planner"] = "structured"
    prompt_version: str
    output_schema: str | None
    primary: str | None = None
    fallbacks: tuple[str, ...] | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    effort: str | None = None
    max_tokens: int = Field(gt=0, le=128_000)
    timeout_s: float = Field(gt=0, le=600)
    second_opinion: bool = False
    second_opinion_model: str | None = None
    cost_ceiling_usd: Decimal = Field(gt=0)
    # Bank account numbers / IBANs are redacted before a call unless the task reads them.
    allow_bank_details: bool = False

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.mode == "structured" and not self.output_schema:
            raise ValueError("structured tasks need an output_schema")
        if self.mode in ("chat", "planner") and (self.output_schema or self.second_opinion):
            raise ValueError(f"{self.mode} tasks have no output_schema or second opinion")
        return self


class RouterConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    models: dict[str, ModelSpec]
    tiers: dict[ModelTier, TierSpec]
    tasks: dict[str, TaskSpec]

    @model_validator(mode="after")
    def _references(self) -> Self:
        for tier, spec in self.tiers.items():
            for m in (spec.primary, *spec.fallbacks):
                if m not in self.models:
                    raise ValueError(f"tier {tier}: unknown model {m!r}")
        for name, task in self.tasks.items():
            if task.tier not in self.tiers:
                raise ValueError(f"task {name}: tier {task.tier} has no defaults")
            for m in self.candidates(name):
                if m not in self.models:
                    raise ValueError(f"task {name}: unknown model {m!r}")
            if task.second_opinion and self.second_opinion_model(name) is None:
                raise ValueError(f"task {name}: no second-opinion model from another provider")
        return self

    def task(self, name: str) -> TaskSpec:
        try:
            return self.tasks[name]
        except KeyError:
            raise KeyError(f"unknown AI task {name!r}") from None

    def candidates(self, task_name: str) -> list[str]:
        """Primary then fallbacks, de-duplicated, in order."""
        task = self.task(task_name)
        tier = self.tiers[task.tier]
        primary = task.primary or tier.primary
        fallbacks = task.fallbacks if task.fallbacks is not None else tier.fallbacks
        ordered: list[str] = []
        for m in (primary, *fallbacks):
            if m not in ordered:
                ordered.append(m)
        return ordered

    def second_opinion_model(self, task_name: str) -> str | None:
        """Explicit `second_opinion_model`, else the first candidate from another provider."""
        task = self.task(task_name)
        if task.second_opinion_model:
            return task.second_opinion_model
        candidates = self.candidates(task_name)
        primary_provider = self.models[candidates[0]].provider
        for m in candidates[1:]:
            if self.models[m].provider != primary_provider:
                return m
        return None


def load_router_config(path: Path = TASKS_FILE) -> RouterConfig:
    raw = yaml.safe_load(path.read_text("utf-8"))
    return RouterConfig.model_validate(raw)


@lru_cache
def get_router_config() -> RouterConfig:
    return load_router_config()
