"""Purser's planner: the one open-ended loop in EximFlow (BUILD_PROMPT §6.1, §8.11, ADR 0058-0059).

Each step asks the model (frontier tier, through `ModelRouter.plan_turn`) for text and tool calls.
The model only *asks*; this code decides, deterministically:

- a tool runs only if it is in the set offered for this person (role permissions, narrowed by a
  skill's allow-list) and its input validates;
- the step limit and the per-turn budget stop the loop; the router stops it on the tenant's daily
  budget, rate limit or provider outage;
- **taint**: once a tool has returned untrusted content (message text, document text), no further
  tool call runs in this turn. The tools stay declared (stable prompt prefix) but are disabled, and
  any call the model still makes is refused. A tool call that untrusted content asks for can
  therefore never happen: the model can only see that content after the calls of its step were
  decided (ADR 0059);
- draft tools only create approvals (never send, pay, file or delete).

The answer's citations are checked against the records the tools returned (`citations.py`).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from pydantic import ValidationError

from app.ai.purser.citations import CitationCheck, check_citations
from app.ai.purser.language import ascii_digits
from app.ai.purser.tools import RecordRef, ToolDefinition, ToolInput, ToolOutcome
from app.ai.router.router import ModelRouter, Reason, RunContext
from app.clients.llm.base import LLMMessage, ToolCallPart, ToolResultPart
from app.core import copy
from app.core.constants import AIRunStatus
from app.core.purser_constants import PurserMessageStatus, StopReason, ToolStatus
from app.core.tenancy import TenantContext

PLANNER_TASK = "purser_planner"


class Toolbox(Protocol):
    """Runs a validated tool call for one person in one tenant (implementations are always
    tenant-scoped and re-check the permission)."""

    async def execute(self, tool: ToolDefinition, args: ToolInput) -> ToolOutcome: ...


@dataclass(frozen=True)
class PlannerSettings:
    max_steps: int = 6
    max_turn_cost_usd: Decimal = Decimal("2.00")


@dataclass(frozen=True)
class TextChunk:
    text: str


@dataclass(frozen=True)
class ToolStarted:
    call_id: str
    name: str


@dataclass(frozen=True)
class ToolFinished:
    call_id: str
    name: str
    status: ToolStatus
    records: tuple[RecordRef, ...]


@dataclass(frozen=True)
class ToolLog:
    call_id: str
    name: str
    arguments: dict[str, object]
    status: ToolStatus
    records: tuple[RecordRef, ...]
    message: str | None

    def as_json(self) -> dict[str, object]:
        return {
            "id": self.call_id,
            "name": self.name,
            "arguments": self.arguments,
            "status": self.status.value,
            "records": [r.as_json() for r in self.records],
            "message": self.message,
        }


@dataclass
class PlannerResult:
    status: PurserMessageStatus = PurserMessageStatus.COMPLETE
    stop_reason: StopReason | None = None
    raw_text: str = ""
    checked: CitationCheck | None = None
    tools: list[ToolLog] = field(default_factory=list)
    read_untrusted: bool = False
    ai_run_ids: list[uuid.UUID] = field(default_factory=list)
    approval_ids: list[uuid.UUID] = field(default_factory=list)
    memory_ids: list[uuid.UUID] = field(default_factory=list)
    cost_usd: Decimal = Decimal(0)
    steps: int = 0

    @property
    def text(self) -> str:
        return self.checked.text if self.checked else self.raw_text


@dataclass(frozen=True)
class Done:
    result: PlannerResult


type PlannerEvent = TextChunk | ToolStarted | ToolFinished | Done

_DEFERRED_STOPS: Mapping[str | None, StopReason] = {
    Reason.BUDGET_EXHAUSTED: StopReason.TENANT_BUDGET,
    Reason.BUDGET_STORE_UNAVAILABLE: StopReason.TENANT_BUDGET,
    Reason.RATE_LIMITED: StopReason.RATE_LIMITED,
    Reason.PROVIDERS_UNAVAILABLE: StopReason.PROVIDERS_UNAVAILABLE,
}


class PurserPlanner:
    def __init__(
        self,
        router: ModelRouter,
        toolbox: Toolbox,
        tools: Sequence[ToolDefinition],
        *,
        settings: PlannerSettings | None = None,
        task: str = PLANNER_TASK,
    ) -> None:
        self._router = router
        self._toolbox = toolbox
        self._tools = {t.name: t for t in tools}
        self._specs = tuple(t.spec() for t in tools)
        self._settings = settings or PlannerSettings()
        self._task = task

    async def run(
        self,
        ctx: TenantContext,
        *,
        history: Sequence[LLMMessage],
        question: str,
        prompt_vars: Mapping[str, str],
        citable: Mapping[tuple[str, uuid.UUID], RecordRef] | None = None,
        meta: RunContext,
    ) -> AsyncIterator[PlannerEvent]:
        result = PlannerResult()
        records: dict[tuple[str, uuid.UUID], RecordRef] = dict(citable or {})
        messages: list[LLMMessage] = [*history, LLMMessage.user(question)]
        texts: list[str] = []
        tainted = False
        nonce = secrets.token_hex(8)
        for step in range(self._settings.max_steps):
            if result.cost_usd >= self._settings.max_turn_cost_usd:
                result.status, result.stop_reason = (
                    PurserMessageStatus.STOPPED,
                    StopReason.TURN_BUDGET,
                )
                break
            stream = self._router.plan_turn(
                ctx,
                self._task,
                messages=messages,
                tools=self._specs,
                tools_enabled=bool(self._specs) and not tainted,
                meta=meta,
                prompt_vars=prompt_vars,
            )
            step_text: list[str] = []
            async for chunk in stream:
                step_text.append(chunk)
                yield TextChunk(ascii_digits(chunk))
            turn = stream.result
            assert turn is not None
            result.steps = step + 1
            result.ai_run_ids.append(turn.run.id)
            result.cost_usd += turn.cost_usd
            texts.append("".join(step_text))
            if turn.status is AIRunStatus.DEFERRED:
                result.status = PurserMessageStatus.STOPPED
                result.stop_reason = _DEFERRED_STOPS.get(
                    turn.reason, StopReason.PROVIDERS_UNAVAILABLE
                )
                break
            if turn.status is not AIRunStatus.SUCCEEDED or turn.assistant is None:
                result.status = PurserMessageStatus.FAILED
                result.stop_reason = StopReason.NO_ANSWER
                break
            if not turn.tool_calls:
                break
            if step == self._settings.max_steps - 1:
                result.status, result.stop_reason = (
                    PurserMessageStatus.STOPPED,
                    StopReason.STEP_LIMIT,
                )
                break
            messages.append(turn.assistant)
            results: list[ToolResultPart] = []
            step_untrusted = False
            for call in turn.tool_calls:
                yield ToolStarted(call.id, call.name)
                outcome = await self._call(call, tainted=tainted)
                if outcome.status is ToolStatus.OK and outcome.untrusted:
                    step_untrusted = True
                for ref in outcome.records:
                    records.setdefault(ref.key, ref)
                result.approval_ids.extend(outcome.approval_ids)
                result.memory_ids.extend(outcome.memory_ids)
                result.tools.append(
                    ToolLog(
                        call.id,
                        call.name,
                        dict(call.arguments),
                        outcome.status,
                        outcome.records,
                        outcome.message,
                    )
                )
                results.append(
                    ToolResultPart(call.id, outcome.render(nonce), is_error=outcome.is_error)
                )
                yield ToolFinished(call.id, call.name, outcome.status, outcome.records)
            if step_untrusted:
                tainted = True
                result.read_untrusted = True
            messages.append(LLMMessage("user", tuple(results)))
        result.raw_text = ascii_digits("".join(texts)).strip()
        if result.stop_reason is not None and result.stop_reason is not StopReason.NO_ANSWER:
            note = copy.PURSER_STOPPED[result.stop_reason.value]
            result.raw_text = f"{result.raw_text}\n\n{note}".strip()
        result.checked = check_citations(result.raw_text, records)
        yield Done(result)

    async def _call(self, call: ToolCallPart, *, tainted: bool) -> ToolOutcome:
        tool = self._tools.get(call.name)
        if tool is None:
            # Not offered to this person (role, skill allow-list) or not a tool at all.
            return ToolOutcome.fail(ToolStatus.DENIED, copy.PURSER["tool_denied"])
        if tainted:
            return ToolOutcome.fail(ToolStatus.BLOCKED, copy.PURSER["tool_blocked_untrusted"])
        try:
            args = tool.input_model.model_validate(call.arguments)
        except ValidationError as exc:
            errors = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}"
                for e in exc.errors(include_url=False, include_input=False)
            )
            return ToolOutcome.fail(ToolStatus.ERROR, f"Invalid arguments: {errors}"[:1000])
        return await self._toolbox.execute(tool, args)
