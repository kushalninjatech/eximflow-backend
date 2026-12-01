"""`ModelRouter` — every model call in EximFlow goes through here (BUILD_PROMPT §7, ADR 0013).

For a structured task:

1. Resolve the task (tasks.yaml), its prompt version and output schema; redact bank details unless
   the task may read them; count the run against the tenant's rate limit.
2. Try candidates in order (primary, then fallbacks), skipping providers that are not configured,
   whose circuit is open, or whose worst-case cost is over the task's ceiling. Before each call the
   tenant's daily budget must cover the worst case.
3. Validate the output against the Pydantic model. On failure, retry the same model once with the
   validation error; then fall back to the next model.
4. Optionally ask a second model from another provider; disagreement means review.
5. Return a `RouterResult`: `succeeded`, `needs_review` (models answered but no valid/agreed output)
   or `deferred` (nothing could be asked: providers down, rate limit, budget — re-queue later).

Model and provider failures never raise to callers. Every provider call writes an `llm_calls` row
under the run's `ai_runs` row and a tracing span. Requests carry no tools.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from app.ai.prompts.registry import Prompt, PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import ModelSpec, RouterConfig, TaskSpec
from app.ai.router.costs import call_cost, estimate_max_cost
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import AIRunRecorder, FeatureGate
from app.ai.router.redaction import RedactionResult, redact_text
from app.ai.schemas import resolve_output_schema
from app.clients.budget.base import BudgetStoreUnavailableError
from app.clients.llm.base import (
    ContentPart,
    ImagePart,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LLMRequest,
    LLMUsage,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
    StreamEnd,
    StructuredResponse,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    ToolSpec,
    TurnEnd,
)
from app.clients.llmtrace.base import GenerationEvent, LLMTracer, NoopTracer
from app.core import clock, metrics
from app.core.ai_features import disabled_error
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.shadow import in_shadow
from app.core.tenancy import TenantContext
from app.schemas.ai_run import AIRunCreate, AIRunFinish, AIRunRef, LLMCallCreate

log = get_logger("ai.router")

# Fields that legitimately differ between two correct answers.
SECOND_OPINION_IGNORED_FIELDS = frozenset({"confidence", "evidence"})
DEFAULT_RETRY_AFTER_S = 60.0
# Grace on top of the task timeout before the router abandons a call the SDK didn't time out.
TIMEOUT_GRACE_S = 5.0

VALIDATION_FEEDBACK = (
    "Your previous reply did not match the required JSON schema. Validation errors:\n{errors}\n"
    "Reply again with only a JSON object that matches the schema."
)


class Reason:
    RATE_LIMITED = "rate_limited"
    BUDGET_EXHAUSTED = "budget_exhausted"
    BUDGET_STORE_UNAVAILABLE = "budget_store_unavailable"
    PROVIDERS_UNAVAILABLE = "providers_unavailable"
    NO_VALID_OUTPUT = "no_valid_output"
    OVER_COST_CEILING = "over_cost_ceiling"
    SECOND_OPINION_DISAGREES = "second_opinion_disagrees"
    SECOND_OPINION_UNAVAILABLE = "second_opinion_unavailable"
    STREAM_INTERRUPTED = "stream_interrupted"


@dataclass(frozen=True, slots=True)
class RunContext:
    """Why a run happens. `input_refs` are ids/hashes of the inputs, never their content."""

    workflow: str
    node: str
    input_refs: Mapping[str, str] = field(default_factory=dict)
    shipment_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    model: str
    provider: str
    purpose: LLMCallPurpose
    status: LLMCallStatus | None  # None: skipped without a call
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class RouterResult[T: BaseModel]:
    status: AIRunStatus
    output: T | None
    run: AIRunRef
    trace_id: str
    task: str
    prompt_version: str
    model: str | None = None
    provider: str | None = None
    usage: LLMUsage = field(default_factory=LLMUsage)
    cost_usd: Decimal = Decimal(0)
    latency_ms: int = 0
    attempts: tuple[Attempt, ...] = ()
    reason: str | None = None
    retry_after_s: float | None = None
    second_opinion_agrees: bool | None = None
    redactions: Mapping[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status is AIRunStatus.SUCCEEDED and self.output is not None


@dataclass
class _Run:
    ctx: TenantContext
    task_name: str
    task: TaskSpec
    prompt: Prompt
    ref: AIRunRef
    trace_id: str
    meta: RunContext
    started: float = field(default_factory=time.perf_counter)
    usage: LLMUsage = field(default_factory=LLMUsage)
    cost: Decimal = Decimal(0)
    calls: int = 0
    attempts: list[Attempt] = field(default_factory=list)
    redactions: dict[str, int] = field(default_factory=dict)
    answered: bool = False  # some model produced an answer (valid, invalid or refused)
    rejected: bool = False  # some provider rejected the request itself

    def skip(self, model: str, provider: str, purpose: LLMCallPurpose, why: str) -> None:
        self.attempts.append(Attempt(model, provider, purpose, None, why))


class ModelRouter:
    def __init__(
        self,
        config: RouterConfig,
        providers: Mapping[str, LLMProvider],
        *,
        prompts: PromptRegistry,
        recorder: AIRunRecorder,
        budget: BudgetGuard,
        tracer: LLMTracer | None = None,
        health: ProviderHealth | None = None,
        redactor: Callable[[str], RedactionResult] = redact_text,
        features: FeatureGate | None = None,
    ) -> None:
        self._config = config
        # AI switches (ADR 0080): a run of a task whose feature is off raises before any call.
        self._features = features
        self._providers = providers
        self._prompts = prompts
        self._recorder = recorder
        self._budget = budget
        self._tracer = tracer or NoopTracer()
        self._health = health or ProviderHealth()
        self._redact = redactor

    @property
    def config(self) -> RouterConfig:
        return self._config

    async def require_feature(self, ctx: TenantContext, task_name: str) -> None:
        """Raise `AIFeatureDisabledError` when the task's AI feature is off for the workspace.
        Callers check the switch first and take the manual path; this is the backstop that keeps
        a missed check from reaching a model (no `ai_runs` row, no provider call)."""
        if self._features is None:
            return
        feature = self._config.task(task_name).feature
        decision = await self._features.feature_decision(ctx, feature)
        if decision.enabled:
            return
        # Shadow mode (ADR 0212): only a job running in shadow for this feature may call a model.
        if decision.shadow and in_shadow(feature):
            return
        raise disabled_error(decision)

    # ------------------------------------------------------------------ structured

    async def run[T: BaseModel](
        self,
        ctx: TenantContext,
        task_name: str,
        *,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        meta: RunContext,
        prompt_vars: Mapping[str, str] | None = None,
    ) -> RouterResult[T]:
        task = self._config.task(task_name)
        if task.mode != "structured" or task.output_schema is None:
            raise ValueError(f"task {task_name} is not a structured task")
        if resolve_output_schema(task.output_schema) is not output_type:
            raise TypeError(f"task {task_name} produces {task.output_schema}, not {output_type}")
        await self.require_feature(ctx, task_name)
        prompt = self._prompt(task_name, task)
        system = prompt.render(prompt_vars)
        state = await self._start(ctx, task_name, task, prompt, meta)
        prepared = self._prepare(state, messages)
        try:
            result = await self._structured(state, system, prepared, output_type)
        except BaseException:
            await self._finish(state, AIRunStatus.FAILED, error="router error")
            raise
        await self._finish(
            state,
            result.status,
            reason=result.reason,
            model=result.model,
            provider=result.provider,
            output=result.output.model_dump(mode="json") if result.output is not None else None,
        )
        return result

    async def _structured[T: BaseModel](
        self, state: _Run, system: str, messages: tuple[LLMMessage, ...], output_type: type[T]
    ) -> RouterResult[T]:
        gate = await self._gate(state)
        if gate is not None:
            return self._result(state, AIRunStatus.DEFERRED, None, reason=gate[0], retry=gate[1])

        candidates = self._config.candidates(state.task_name)
        winner: StructuredResponse[T] | None = None
        over_ceiling = 0
        for index, model_id in enumerate(candidates):
            purpose = LLMCallPurpose.PRIMARY if index == 0 else LLMCallPurpose.FALLBACK
            check = await self._check_candidate(state, model_id, purpose, system, messages)
            if check == Reason.OVER_COST_CEILING:
                over_ceiling += 1
                continue
            if check == Reason.BUDGET_EXHAUSTED:
                return self._result(
                    state,
                    AIRunStatus.DEFERRED,
                    None,
                    reason=Reason.BUDGET_EXHAUSTED,
                    retry=DEFAULT_RETRY_AFTER_S,
                )
            if check is not None:
                continue
            winner = await self._ask(state, model_id, purpose, system, messages, output_type)
            if winner is not None:
                break

        if winner is None or winner.parsed is None:
            if not state.answered and not state.rejected and over_ceiling < len(candidates):
                return self._result(
                    state,
                    AIRunStatus.DEFERRED,
                    None,
                    reason=Reason.PROVIDERS_UNAVAILABLE,
                    retry=self._retry_after(candidates),
                )
            reason = (
                Reason.OVER_COST_CEILING
                if over_ceiling == len(candidates)
                else Reason.NO_VALID_OUTPUT
            )
            return self._result(state, AIRunStatus.NEEDS_REVIEW, None, reason=reason)

        agrees: bool | None = None
        status: AIRunStatus = AIRunStatus.SUCCEEDED
        review_reason: str | None = None
        if state.task.second_opinion:
            agrees = await self._second_opinion(state, winner, system, messages, output_type)
            if agrees is None:
                status, review_reason = AIRunStatus.NEEDS_REVIEW, Reason.SECOND_OPINION_UNAVAILABLE
            elif not agrees:
                status, review_reason = AIRunStatus.NEEDS_REVIEW, Reason.SECOND_OPINION_DISAGREES
        return self._result(
            state,
            status,
            winner.parsed,
            reason=review_reason,
            model=winner.model,
            provider=winner.provider,
            agrees=agrees,
        )

    async def _ask[T: BaseModel](
        self,
        state: _Run,
        model_id: str,
        purpose: LLMCallPurpose,
        system: str,
        messages: tuple[LLMMessage, ...],
        output_type: type[T],
    ) -> StructuredResponse[T] | None:
        """One model: a call, and one retry carrying the validation error if the output is bad."""
        first = await self._call_structured(state, model_id, purpose, system, messages, output_type)
        if first is None or first.parsed is not None:
            return first
        retry_messages = (
            *messages,
            LLMMessage.assistant(first.raw_text or "(empty reply)"),
            LLMMessage.user(VALIDATION_FEEDBACK.format(errors=first.validation_error)),
        )
        if not await self._affordable(state, model_id, system, retry_messages):
            return None
        second = await self._call_structured(
            state, model_id, LLMCallPurpose.VALIDATION_RETRY, system, retry_messages, output_type
        )
        return second if second is not None and second.parsed is not None else None

    async def _second_opinion[T: BaseModel](
        self,
        state: _Run,
        primary: StructuredResponse[T],
        system: str,
        messages: tuple[LLMMessage, ...],
        output_type: type[T],
    ) -> bool | None:
        model_id = self._config.second_opinion_model(state.task_name)
        if model_id is None:
            return None
        purpose = LLMCallPurpose.SECOND_OPINION
        if await self._check_candidate(state, model_id, purpose, system, messages) is not None:
            return None
        other = await self._ask(state, model_id, purpose, system, messages, output_type)
        if other is None or other.parsed is None or primary.parsed is None:
            return None
        return outputs_agree(primary.parsed, other.parsed)

    async def _call_structured[T: BaseModel](
        self,
        state: _Run,
        model_id: str,
        purpose: LLMCallPurpose,
        system: str,
        messages: tuple[LLMMessage, ...],
        output_type: type[T],
    ) -> StructuredResponse[T] | None:
        spec = self._config.models[model_id]
        provider = self._providers[spec.provider]
        request = self._request(state, model_id, spec, system, messages)
        started = time.perf_counter()
        try:
            async with asyncio.timeout(state.task.timeout_s + TIMEOUT_GRACE_S):
                response = await provider.complete_structured(request, output_type)
        except Exception as exc:  # noqa: BLE001 - model failures never reach callers
            await self._failed_call(state, spec, model_id, purpose, exc, _ms(started))
            return None
        self._health.record_success(spec.provider)
        state.answered = True
        status = LLMCallStatus.OK if response.parsed is not None else LLMCallStatus.INVALID_OUTPUT
        await self._record_call(
            state,
            spec,
            model_id,
            purpose,
            status,
            response.usage,
            response.latency_ms,
            request_id=response.request_id,
            error=response.validation_error,
            output=response.raw_text,
        )
        return response

    # ------------------------------------------------------------------ chat

    def stream_chat(
        self,
        ctx: TenantContext,
        task_name: str,
        *,
        messages: Sequence[LLMMessage],
        meta: RunContext,
        prompt_vars: Mapping[str, str] | None = None,
    ) -> ChatStream:
        """Stream a chat answer (Purser). Iterate for text; `result` is set when it ends.

        Falls back to the next model only before the first token; a stream cut mid-answer ends
        with `needs_review` (the partial text is what the user saw).
        """
        task = self._config.task(task_name)
        if task.mode != "chat":
            raise ValueError(f"task {task_name} is not a chat task")
        return ChatStream(self, ctx, task_name, task, list(messages), meta, prompt_vars)

    async def _chat(self, stream: ChatStream) -> AsyncIterator[str]:
        task = stream.task
        await self.require_feature(stream.ctx, stream.task_name)
        prompt = self._prompt(stream.task_name, task)
        system = prompt.render(stream.prompt_vars)
        state = await self._start(stream.ctx, stream.task_name, task, prompt, stream.meta)
        messages = self._prepare(state, stream.messages)
        try:
            gate = await self._gate(state)
            if gate is not None:
                stream.result = self._result(
                    state, AIRunStatus.DEFERRED, None, reason=gate[0], retry=gate[1]
                )
            else:
                async for text in self._chat_candidates(state, stream, system, messages):
                    yield text
        except BaseException:
            await self._finish(state, AIRunStatus.FAILED, error="router error")
            raise
        result = stream.result
        assert result is not None
        await self._finish(
            state, result.status, reason=result.reason, model=result.model, provider=result.provider
        )

    async def _chat_candidates(
        self, state: _Run, stream: ChatStream, system: str, messages: tuple[LLMMessage, ...]
    ) -> AsyncIterator[str]:
        candidates = self._config.candidates(state.task_name)
        for model_id in candidates:
            purpose = LLMCallPurpose.CHAT
            check = await self._check_candidate(state, model_id, purpose, system, messages)
            if check == Reason.BUDGET_EXHAUSTED:
                stream.result = self._result(
                    state, AIRunStatus.DEFERRED, None, reason=check, retry=DEFAULT_RETRY_AFTER_S
                )
                return
            if check is not None:
                continue
            spec = self._config.models[model_id]
            request = self._request(state, model_id, spec, system, messages)
            started = time.perf_counter()
            emitted = False
            try:
                async with asyncio.timeout(state.task.timeout_s + TIMEOUT_GRACE_S):
                    async for event in self._providers[spec.provider].stream_text(request):
                        if isinstance(event, TextDelta):
                            emitted = True
                            yield event.text
                        elif isinstance(event, StreamEnd):
                            self._health.record_success(spec.provider)
                            state.answered = True
                            await self._record_call(
                                state,
                                spec,
                                model_id,
                                purpose,
                                LLMCallStatus.OK,
                                event.usage,
                                event.latency_ms,
                                request_id=event.request_id,
                            )
            except Exception as exc:  # noqa: BLE001 - model failures never reach callers
                await self._failed_call(state, spec, model_id, purpose, exc, _ms(started))
                if emitted:
                    stream.result = self._result(
                        state,
                        AIRunStatus.NEEDS_REVIEW,
                        None,
                        reason=Reason.STREAM_INTERRUPTED,
                        model=model_id,
                        provider=spec.provider,
                    )
                    return
                continue
            stream.result = self._result(
                state, AIRunStatus.SUCCEEDED, None, model=model_id, provider=spec.provider
            )
            return
        if not state.answered and not state.rejected:
            stream.result = self._result(
                state,
                AIRunStatus.DEFERRED,
                None,
                reason=Reason.PROVIDERS_UNAVAILABLE,
                retry=self._retry_after(candidates),
            )
        else:
            stream.result = self._result(
                state, AIRunStatus.NEEDS_REVIEW, None, reason=Reason.NO_VALID_OUTPUT
            )

    # ------------------------------------------------------------------ planner (Purser)

    def plan_turn(
        self,
        ctx: TenantContext,
        task_name: str,
        *,
        messages: Sequence[LLMMessage],
        tools: Sequence[ToolSpec],
        tools_enabled: bool,
        meta: RunContext,
        prompt_vars: Mapping[str, str] | None = None,
    ) -> PlannerStream:
        """One planner step (ADR 0058): stream text, then `result` holds the tool calls the
        model asked for. The router never runs a tool; the caller decides. Only `planner` tasks
        and models with `supports_tools` take this path. Falls back before the first token."""
        task = self._config.task(task_name)
        if task.mode != "planner":
            raise ValueError(f"task {task_name} is not a planner task")
        return PlannerStream(
            self,
            ctx,
            task_name,
            task,
            list(messages),
            tuple(tools),
            tools_enabled,
            meta,
            prompt_vars,
        )

    async def _plan(self, stream: PlannerStream) -> AsyncIterator[str]:
        await self.require_feature(stream.ctx, stream.task_name)
        prompt = self._prompt(stream.task_name, stream.task)
        system = prompt.render(stream.prompt_vars)
        state = await self._start(stream.ctx, stream.task_name, stream.task, prompt, stream.meta)
        stream.run = state.ref
        messages = self._prepare(state, stream.messages)
        try:
            gate = await self._gate(state)
            if gate is not None:
                stream.result = self._turn_result(state, AIRunStatus.DEFERRED, None, gate)
            else:
                async for text in self._plan_candidates(state, stream, system, messages):
                    yield text
        except BaseException:
            await self._finish(state, AIRunStatus.FAILED, error="router error")
            raise
        result = stream.result
        assert result is not None
        await self._finish(
            state,
            result.status,
            reason=result.reason,
            model=result.model,
            provider=result.provider,
            output=(
                {"tool_calls": [{"name": c.name} for c in result.tool_calls]}
                if result.status is AIRunStatus.SUCCEEDED
                else None
            ),
        )

    async def _plan_candidates(
        self, state: _Run, stream: PlannerStream, system: str, messages: tuple[LLMMessage, ...]
    ) -> AsyncIterator[str]:
        candidates = [
            m
            for m in self._config.candidates(state.task_name)
            if self._config.models[m].supports_tools
        ]
        for model_id in candidates:
            purpose = LLMCallPurpose.CHAT
            check = await self._check_candidate(state, model_id, purpose, system, messages)
            if check == Reason.BUDGET_EXHAUSTED:
                stream.result = self._turn_result(
                    state, AIRunStatus.DEFERRED, None, (check, DEFAULT_RETRY_AFTER_S)
                )
                return
            if check is not None:
                continue
            spec = self._config.models[model_id]
            request = self._request(state, model_id, spec, system, messages)
            started = time.perf_counter()
            emitted = False
            end: TurnEnd | None = None
            try:
                async with asyncio.timeout(state.task.timeout_s + TIMEOUT_GRACE_S):
                    async for event in self._providers[spec.provider].stream_turn(
                        request, stream.tools, tools_enabled=stream.tools_enabled
                    ):
                        if isinstance(event, TextDelta):
                            emitted = True
                            yield event.text
                        else:
                            end = event
                            self._health.record_success(spec.provider)
                            state.answered = True
                            await self._record_call(
                                state,
                                spec,
                                model_id,
                                purpose,
                                LLMCallStatus.OK,
                                event.usage,
                                event.latency_ms,
                                request_id=event.request_id,
                            )
            except Exception as exc:  # noqa: BLE001 - model failures never reach callers
                await self._failed_call(state, spec, model_id, purpose, exc, _ms(started))
                if emitted:
                    stream.result = self._turn_result(
                        state,
                        AIRunStatus.NEEDS_REVIEW,
                        None,
                        (Reason.STREAM_INTERRUPTED, None),
                        model=model_id,
                        provider=spec.provider,
                    )
                    return
                continue
            if end is None:  # pragma: no cover - adapters always end a turn
                continue
            stream.result = self._turn_result(
                state, AIRunStatus.SUCCEEDED, end, None, model=model_id, provider=spec.provider
            )
            return
        if not state.answered and not state.rejected:
            stream.result = self._turn_result(
                state,
                AIRunStatus.DEFERRED,
                None,
                (Reason.PROVIDERS_UNAVAILABLE, self._retry_after(candidates or [])),
            )
        else:
            stream.result = self._turn_result(
                state, AIRunStatus.NEEDS_REVIEW, None, (Reason.NO_VALID_OUTPUT, None)
            )

    def _turn_result(
        self,
        state: _Run,
        status: AIRunStatus,
        end: TurnEnd | None,
        why: tuple[str, float | None] | None,
        *,
        model: str | None = None,
        provider: str | None = None,
    ) -> TurnResult:
        return TurnResult(
            status=status,
            run=state.ref,
            model=model,
            provider=provider,
            usage=state.usage,
            cost_usd=state.cost,
            tool_calls=end.tool_calls if end is not None else (),
            assistant=end.assistant if end is not None else None,
            stop_reason=end.stop_reason if end is not None else None,
            reason=why[0] if why else None,
            retry_after_s=why[1] if why else None,
            redactions=dict(state.redactions),
        )

    # ------------------------------------------------------------------ shared steps

    def _prompt(self, task_name: str, task: TaskSpec) -> Prompt:
        prompt = self._prompts.get(task_name, task.prompt_version)
        if prompt.output_schema != task.output_schema:
            raise ValueError(
                f"prompt {task_name}/{task.prompt_version} declares {prompt.output_schema}, "
                f"tasks.yaml declares {task.output_schema}"
            )
        return prompt

    async def _start(
        self, ctx: TenantContext, task_name: str, task: TaskSpec, prompt: Prompt, meta: RunContext
    ) -> _Run:
        run_id = new_id()
        trace_id = self._safe_trace_id(run_id)
        create = AIRunCreate(
            id=run_id,
            created_at=clock.now(),
            workflow=meta.workflow,
            node=meta.node,
            task=task_name,
            tier=task.tier,
            prompt_id=prompt.id,
            prompt_version=prompt.version,
            prompt_hash=prompt.content_hash,
            input_refs=dict(meta.input_refs),
            trace_id=trace_id,
            shipment_id=meta.shipment_id,
        )
        ref = await self._recorder.start_run(ctx, create)
        return _Run(ctx, task_name, task, prompt, ref, trace_id, meta)

    def _prepare(self, state: _Run, messages: Sequence[LLMMessage]) -> tuple[LLMMessage, ...]:
        if state.task.allow_bank_details:
            return tuple(messages)
        prepared: list[LLMMessage] = []
        for message in messages:
            parts: list[ContentPart] = []
            for part in message.parts:
                if isinstance(part, TextPart):
                    parts.append(TextPart(self._redact_counted(state, part.text)))
                elif isinstance(part, ToolResultPart):
                    parts.append(replace(part, content=self._redact_counted(state, part.content)))
                else:
                    parts.append(part)
            prepared.append(replace(message, parts=tuple(parts)))
        return tuple(prepared)

    def _redact_counted(self, state: _Run, text: str) -> str:
        redacted = self._redact(text)
        for kind, n in redacted.counts.items():
            state.redactions[kind] = state.redactions.get(kind, 0) + n
        return redacted.text

    async def _gate(self, state: _Run) -> tuple[str, float] | None:
        try:
            if not await self._budget.acquire_rate(state.ctx.tenant_id):
                return Reason.RATE_LIMITED, DEFAULT_RETRY_AFTER_S
        except BudgetStoreUnavailableError:
            return Reason.BUDGET_STORE_UNAVAILABLE, DEFAULT_RETRY_AFTER_S
        return None

    async def _check_candidate(
        self,
        state: _Run,
        model_id: str,
        purpose: LLMCallPurpose,
        system: str,
        messages: Sequence[LLMMessage],
    ) -> str | None:
        """None when the model can be called now; otherwise why not."""
        spec = self._config.models[model_id]
        if spec.provider not in self._providers:
            state.skip(model_id, spec.provider, purpose, "not_configured")
            return "not_configured"
        if not self._health.available(spec.provider):
            state.skip(model_id, spec.provider, purpose, "circuit_open")
            return "circuit_open"
        if not spec.supports_images and any(
            isinstance(p, ImagePart) for m in messages for p in m.parts
        ):
            state.skip(model_id, spec.provider, purpose, "no_image_support")
            return "no_image_support"
        estimate = self._estimate(state, spec, system, messages)
        if estimate > state.task.cost_ceiling_usd:
            state.skip(model_id, spec.provider, purpose, Reason.OVER_COST_CEILING)
            return Reason.OVER_COST_CEILING
        if not await self._affordable(state, model_id, system, messages):
            state.skip(model_id, spec.provider, purpose, Reason.BUDGET_EXHAUSTED)
            return Reason.BUDGET_EXHAUSTED
        return None

    def _estimate(
        self, state: _Run, spec: ModelSpec, system: str, messages: Sequence[LLMMessage]
    ) -> Decimal:
        chars = len(system) + sum(len(m.text) for m in messages)
        images = sum(1 for m in messages for p in m.parts if isinstance(p, ImagePart))
        return estimate_max_cost(
            spec, input_chars=chars, images=images, max_tokens=state.task.max_tokens
        )

    async def _affordable(
        self, state: _Run, model_id: str, system: str, messages: Sequence[LLMMessage]
    ) -> bool:
        estimate = self._estimate(state, self._config.models[model_id], system, messages)
        try:
            return await self._budget.can_spend(state.ctx.tenant_id, estimate)
        except BudgetStoreUnavailableError:
            return False

    def _request(
        self,
        state: _Run,
        model_id: str,
        spec: ModelSpec,
        system: str,
        messages: tuple[LLMMessage, ...],
    ) -> LLMRequest:
        return LLMRequest(
            task=state.task_name,
            model=model_id,
            system=system,
            messages=messages,
            max_tokens=state.task.max_tokens,
            timeout_s=state.task.timeout_s,
            temperature=state.task.temperature if spec.supports_temperature else None,
            effort=state.task.effort,
            schema_name=state.task.output_schema or "output",
        )

    async def _failed_call(
        self,
        state: _Run,
        spec: ModelSpec,
        model_id: str,
        purpose: LLMCallPurpose,
        exc: Exception,
        latency_ms: int,
    ) -> None:
        usage = LLMUsage()
        request_id = None
        if isinstance(exc, LLMProviderError):
            usage, request_id, detail = exc.usage, exc.request_id, exc.message
        else:
            detail = type(exc).__name__
        if isinstance(exc, ProviderRefusalError):
            status = LLMCallStatus.REFUSED
            state.answered = True
        elif isinstance(exc, ProviderRejectedError):
            status = LLMCallStatus.REJECTED
            state.rejected = True
        else:  # ProviderUnavailableError, timeouts, unexpected adapter errors
            status = LLMCallStatus.UNAVAILABLE
            self._health.record_failure(spec.provider)
        if not isinstance(
            exc, ProviderUnavailableError | ProviderRejectedError | ProviderRefusalError
        ):
            log.warning("llm_call_error", task=state.task_name, model=model_id, error=detail)
        await self._record_call(
            state,
            spec,
            model_id,
            purpose,
            status,
            usage,
            latency_ms,
            request_id=request_id,
            error=detail,
        )

    async def _record_call(
        self,
        state: _Run,
        spec: ModelSpec,
        model_id: str,
        purpose: LLMCallPurpose,
        status: LLMCallStatus,
        usage: LLMUsage,
        latency_ms: int,
        *,
        request_id: str | None = None,
        error: str | None = None,
        output: str | None = None,
    ) -> None:
        cost = call_cost(spec, usage)
        state.calls += 1
        state.usage = state.usage + usage
        state.cost += cost
        state.attempts.append(Attempt(model_id, spec.provider, purpose, status, error))
        metrics.record_ai_cost(state.ctx.tenant_id, cost, task=state.task_name)
        try:
            await self._budget.record_spend(state.ctx.tenant_id, cost)
        except BudgetStoreUnavailableError:
            # llm_calls stays the source of truth for spend; the counter catches up next call.
            log.warning("ai_budget_record_failed", task=state.task_name)
        await self._recorder.record_call(
            state.ctx,
            LLMCallCreate(
                ai_run_id=state.ref.id,
                created_at=clock.now(),
                task=state.task_name,
                attempt=state.calls,
                purpose=purpose,
                status=status,
                model=model_id,
                provider=spec.provider,
                prompt_id=state.prompt.id,
                prompt_version=state.prompt.version,
                input_tokens=usage.input_tokens,
                cached_input_tokens=usage.cached_input_tokens,
                cache_write_tokens=usage.cache_write_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                provider_request_id=request_id,
                error=error,
                trace_id=state.trace_id,
            ),
        )
        self._trace(state, model_id, spec, purpose, status, usage, cost, latency_ms, error, output)

    def _trace(
        self,
        state: _Run,
        model_id: str,
        spec: ModelSpec,
        purpose: LLMCallPurpose,
        status: LLMCallStatus,
        usage: LLMUsage,
        cost: Decimal,
        latency_ms: int,
        error: str | None,
        output: str | None,
    ) -> None:
        metadata = {
            "tenant_id": str(state.ctx.tenant_id),
            "workflow": state.meta.workflow,
            "node": state.meta.node,
            "purpose": purpose.value,
        }
        if state.meta.shipment_id is not None:
            metadata["shipment_id"] = str(state.meta.shipment_id)
        try:
            self._tracer.record_generation(
                GenerationEvent(
                    trace_id=state.trace_id,
                    run_id=state.ref.id,
                    name=state.task_name,
                    model=model_id,
                    provider=spec.provider,
                    status=status.value,
                    usage=usage,
                    cost_usd=cost,
                    latency_ms=latency_ms,
                    prompt_id=state.prompt.id,
                    prompt_version=state.prompt.version,
                    metadata=metadata,
                    output=output,
                    error=error,
                )
            )
        except Exception as exc:  # noqa: BLE001 - tracing is best-effort
            log.warning("llm_trace_failed", error=type(exc).__name__)

    def _safe_trace_id(self, run_id: uuid.UUID) -> str:
        try:
            return self._tracer.trace_id_for(run_id)
        except Exception:  # noqa: BLE001 - tracing is best-effort
            return run_id.hex

    def _retry_after(self, candidates: Sequence[str]) -> float:
        waits = [self._health.retry_after_s(self._config.models[m].provider) for m in candidates]
        known = [w for w in waits if w is not None and w > 0]
        return min(known) if known else DEFAULT_RETRY_AFTER_S

    def _result[T: BaseModel](
        self,
        state: _Run,
        status: AIRunStatus,
        output: T | None,
        *,
        reason: str | None = None,
        retry: float | None = None,
        model: str | None = None,
        provider: str | None = None,
        agrees: bool | None = None,
    ) -> RouterResult[T]:
        return RouterResult(
            status=status,
            output=output,
            run=state.ref,
            trace_id=state.trace_id,
            task=state.task_name,
            prompt_version=state.prompt.version,
            model=model,
            provider=provider,
            usage=state.usage,
            cost_usd=state.cost,
            latency_ms=_ms(state.started),
            attempts=tuple(state.attempts),
            reason=reason,
            retry_after_s=retry,
            second_opinion_agrees=agrees,
            redactions=dict(state.redactions),
        )

    async def _finish(
        self,
        state: _Run,
        status: AIRunStatus,
        *,
        reason: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        await self._recorder.finish_run(
            state.ctx,
            state.ref,
            AIRunFinish(
                status=status,
                finished_at=clock.now(),
                reason=reason,
                model=model,
                provider=provider,
                output=output,
                attempts=state.calls,
                error=error,
                input_tokens=state.usage.input_tokens,
                cached_input_tokens=state.usage.cached_input_tokens,
                cache_write_tokens=state.usage.cache_write_tokens,
                output_tokens=state.usage.output_tokens,
                cost_usd=state.cost,
                latency_ms=_ms(state.started),
            ),
        )


class ChatStream:
    """Async-iterable chat answer; `result` is available once iteration finishes."""

    def __init__(
        self,
        router: ModelRouter,
        ctx: TenantContext,
        task_name: str,
        task: TaskSpec,
        messages: list[LLMMessage],
        meta: RunContext,
        prompt_vars: Mapping[str, str] | None,
    ) -> None:
        self._router = router
        self.ctx = ctx
        self.task_name = task_name
        self.task = task
        self.messages = messages
        self.meta = meta
        self.prompt_vars = prompt_vars
        self.result: RouterResult[BaseModel] | None = None

    def __aiter__(self) -> AsyncIterator[str]:
        return self._router._chat(self)


@dataclass(frozen=True, slots=True)
class TurnResult:
    """How one planner step ended. `tool_calls` are requests only; nothing has run."""

    status: AIRunStatus
    run: AIRunRef
    model: str | None
    provider: str | None
    usage: LLMUsage
    cost_usd: Decimal
    tool_calls: tuple[ToolCallPart, ...]
    assistant: LLMMessage | None
    stop_reason: str | None
    reason: str | None
    retry_after_s: float | None
    redactions: Mapping[str, int] = field(default_factory=dict)


class PlannerStream:
    """Async-iterable planner step: text chunks; `result` is set once iteration finishes."""

    def __init__(
        self,
        router: ModelRouter,
        ctx: TenantContext,
        task_name: str,
        task: TaskSpec,
        messages: list[LLMMessage],
        tools: tuple[ToolSpec, ...],
        tools_enabled: bool,
        meta: RunContext,
        prompt_vars: Mapping[str, str] | None,
    ) -> None:
        self._router = router
        self.ctx = ctx
        self.task_name = task_name
        self.task = task
        self.messages = messages
        self.tools = tools
        self.tools_enabled = tools_enabled
        self.meta = meta
        self.prompt_vars = prompt_vars
        self.run: AIRunRef | None = None
        self.result: TurnResult | None = None

    def __aiter__(self) -> AsyncIterator[str]:
        return self._router._plan(self)


def outputs_agree(a: BaseModel, b: BaseModel) -> bool:
    """Two outputs agree when every decision field matches (confidence/evidence ignored)."""
    da = a.model_dump(mode="json", exclude=set(SECOND_OPINION_IGNORED_FIELDS))
    db = b.model_dump(mode="json", exclude=set(SECOND_OPINION_IGNORED_FIELDS))
    return bool(da == db)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
