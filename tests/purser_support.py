"""Shared helpers for Purser tests: a model router over a scripted fake Claude, and readers for
what the planner sent back to the "model" (tool results), so scripts can pick ids like a model."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import load_router_config
from app.ai.router.recording import AIRunRecorder, InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest, ToolResultPart
from app.clients.llm.fake import FakeLLMProvider, FakeReply

TASK = "purser_planner"


@dataclass
class PurserRouter:
    router: ModelRouter
    fake: FakeLLMProvider
    recorder: AIRunRecorder

    def script(self, *steps: FakeReply | Callable[[LLMRequest], FakeReply]) -> None:
        self.fake.push(TASK, *steps)

    def planner_calls(self) -> list[Any]:
        return [c for c in self.fake.calls if c.request.task == TASK]


def make_router(
    *,
    daily_budget: Decimal = Decimal("25"),
    rpm: int = 10_000,
    recorder: AIRunRecorder | None = None,
) -> PurserRouter:
    """The real tasks.yaml (Claude Opus 5.5 primary for the planner) on a scripted fake."""
    fake = FakeLLMProvider(provider_name="anthropic")
    rec = recorder or InMemoryRecorder()
    router = ModelRouter(
        load_router_config(),
        {"anthropic": fake},
        prompts=get_prompt_registry(),
        recorder=rec,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=daily_budget, requests_per_minute=rpm
        ),
    )
    return PurserRouter(router, fake, rec)


def say(text: str, *chunks: str) -> FakeReply:
    return FakeReply(output=text, chunks=chunks or ())


def call(*tools: tuple[str, Mapping[str, Any]], text: str = "") -> FakeReply:
    return FakeReply(output=text, tool_calls=list(tools))


def tool_results(request: LLMRequest) -> list[dict[str, Any]]:
    """The JSON head of every tool result sent so far (oldest first)."""
    out: list[dict[str, Any]] = []
    for message in request.messages:
        for part in message.parts:
            if isinstance(part, ToolResultPart):
                out.append(json.loads(part.content.split("\n", 1)[0]))
    return out


def last_results(request: LLMRequest) -> list[dict[str, Any]]:
    last = request.messages[-1]
    return [
        json.loads(p.content.split("\n", 1)[0])
        for p in last.parts
        if isinstance(p, ToolResultPart)
    ]


def records(request: LLMRequest, kind: str) -> list[dict[str, str]]:
    return [r for res in tool_results(request) for r in res.get("records", []) if r["type"] == kind]


def cite(kind: str, record_id: str) -> str:
    return f"[[{kind}:{record_id}]]"


def raw_tool_text(request: LLMRequest) -> str:
    return "\n".join(
        p.content for m in request.messages for p in m.parts if isinstance(p, ToolResultPart)
    )


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
