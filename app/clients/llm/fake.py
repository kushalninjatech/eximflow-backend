"""Scripted, deterministic LLM provider for tests and credential-free local runs.

Replies are queued per task (or per `task@model`, which wins). A reply is either an output (a dict
is serialised to JSON, a str is returned verbatim so tests can script malformed text), an
`LLMProviderError` to raise, or a `FakeReply` for full control. Every call is recorded in `calls`.
Usage is derived from text length, so cost tests are deterministic.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.clients.llm.base import (
    LLMProviderError,
    LLMRequest,
    LLMUsage,
    ProviderRejectedError,
    StreamEnd,
    StreamEvent,
    StructuredResponse,
    TextDelta,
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


type ScriptItem = FakeReply | Mapping[str, Any] | str | LLMProviderError


@dataclass(frozen=True)
class FakeCall:
    request: LLMRequest
    output_type: str | None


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
                return _as_reply(queue.popleft())
        if self.default is not None:
            return _as_reply(self.default(request))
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

    async def close(self) -> None:
        self.closed = True


def _as_reply(item: ScriptItem) -> FakeReply:
    if isinstance(item, FakeReply):
        return item
    if isinstance(item, LLMProviderError):
        return FakeReply(error=item)
    return FakeReply(output=item)
