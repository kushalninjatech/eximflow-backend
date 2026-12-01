"""Scripted, deterministic LLM provider for tests and credential-free local runs.

Replies are queued per task (or per `task@model`, which wins). A reply is either an output (a dict
is serialised to JSON, a str is returned verbatim so tests can script malformed text), an
`LLMProviderError` to raise, a `FakeReply` for full control, or a callable that builds one from
the request (planner scripts read earlier tool results to pick ids). Every call is recorded in
`calls`. Usage is derived from text length, so cost tests are deterministic.

Planner steps (`stream_turn`) use `FakeReply.tool_calls`: `(name, arguments)` pairs the "model"
asks for; the call ids are deterministic.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.clients.llm.base import (
    ContentPart,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMUsage,
    ProviderRejectedError,
    StreamEnd,
    StreamEvent,
    StructuredResponse,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolSpec,
    TurnEnd,
    TurnEvent,
    parse_output,
    text_of,
)


@dataclass(frozen=True)
class FakeReply:
    output: Mapping[str, Any] | str | None = None
    error: LLMProviderError | None = None
    usage: LLMUsage | None = None
    chunks: Sequence[str] = ()
    latency_ms: int = 5
    tool_calls: Sequence[tuple[str, Mapping[str, Any]]] = ()


type ScriptItem = (
    FakeReply | Mapping[str, Any] | str | LLMProviderError | Callable[[LLMRequest], FakeReply]
)


@dataclass(frozen=True)
class FakeCall:
    request: LLMRequest
    output_type: str | None
    tools: tuple[str, ...] = ()
    tools_enabled: bool | None = None


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass
class FakeLLMProvider:
    provider_name: str = "fake"
    script: dict[str, deque[ScriptItem]] = field(default_factory=lambda: defaultdict(deque))
    default: Callable[[LLMRequest], ScriptItem] | None = None
    calls: list[FakeCall] = field(default_factory=list)
    closed: bool = False

    @property
    def name(self) -> str:
        return self.provider_name

    def push(self, key: str, *items: ScriptItem) -> FakeLLMProvider:
        """Queue replies for a task (`"message_intent"`) or one model (`"message_intent@m"`)."""
        self.script[key].extend(items)
        return self

    def _next(self, request: LLMRequest) -> FakeReply:
        for key in (f"{request.task}@{request.model}", request.task):
            queue = self.script.get(key)
            if queue:
                return _as_reply(queue.popleft(), request)
        if self.default is not None:
            return _as_reply(self.default(request), request)
        raise ProviderRejectedError(
            self.name, request.model, f"no scripted reply for {request.task}"
        )

    def _usage(self, request: LLMRequest, reply: FakeReply, out_text: str) -> LLMUsage:
        if reply.usage is not None:
            return reply.usage
        return LLMUsage(
            input_tokens=estimate_tokens(request.system + text_of(request.messages)),
            output_tokens=estimate_tokens(out_text),
        )

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        self.calls.append(FakeCall(request, output_type.__name__))
        reply = self._next(request)
        if reply.error is not None:
            raise reply.error
        raw = reply.output if isinstance(reply.output, str) else json.dumps(reply.output or {})
        parsed, error = parse_output(raw, output_type)
        return StructuredResponse(
            model=request.model,
            provider=self.name,
            raw_text=raw,
            parsed=parsed,
            validation_error=error,
            usage=self._usage(request, reply, raw),
            latency_ms=reply.latency_ms,
            request_id=f"fake-{len(self.calls)}",
            stop_reason="end_turn",
        )

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        self.calls.append(FakeCall(request, None))
        reply = self._next(request)
        if reply.error is not None:
            raise reply.error
        chunks = list(reply.chunks) or [reply.output if isinstance(reply.output, str) else ""]
        for chunk in chunks:
            yield TextDelta(chunk)
        yield StreamEnd(
            model=request.model,
            provider=self.name,
            usage=self._usage(request, reply, "".join(chunks)),
            latency_ms=reply.latency_ms,
            request_id=f"fake-{len(self.calls)}",
            stop_reason="end_turn",
        )

    async def stream_turn(
        self, request: LLMRequest, tools: Sequence[ToolSpec], *, tools_enabled: bool
    ) -> AsyncIterator[TurnEvent]:
        self.calls.append(
            FakeCall(request, None, tuple(t.name for t in tools), tools_enabled=tools_enabled)
        )
        reply = self._next(request)
        if reply.error is not None:
            raise reply.error
        text = reply.output if isinstance(reply.output, str) else ""
        chunks = list(reply.chunks) or ([text] if text else [])
        for chunk in chunks:
            yield TextDelta(chunk)
        step = len(self.calls)
        calls = tuple(
            ToolCallPart(f"call_{step}_{i}", name, dict(args))
            for i, (name, args) in enumerate(reply.tool_calls)
        )
        parts: list[ContentPart] = [TextPart("".join(chunks))] if chunks else []
        parts.extend(calls)
        yield TurnEnd(
            model=request.model,
            provider=self.name,
            usage=self._usage(request, reply, "".join(chunks) + json.dumps(reply.tool_calls)),
            latency_ms=reply.latency_ms,
            tool_calls=calls,
            assistant=LLMMessage("assistant", tuple(parts)),
            request_id=f"fake-{step}",
            stop_reason="tool_use" if calls else "end_turn",
        )

    async def close(self) -> None:
        self.closed = True


def _as_reply(item: ScriptItem, request: LLMRequest) -> FakeReply:
    if callable(item) and not isinstance(item, Mapping):
        return item(request)
    if isinstance(item, FakeReply):
        return item
    if isinstance(item, LLMProviderError):
        return FakeReply(error=item)
    return FakeReply(output=item)
