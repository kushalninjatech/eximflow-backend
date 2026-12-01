"""Anthropic Claude adapter (official `anthropic` SDK, pinned in uv.lock).

Verified against anthropic 2.15.0 (API version 2026-10-21):
- Structured output: `messages.create(..., output_config={"format": {"type": "json_schema",
  "schema": ...}})`; `anthropic.transform_schema` adapts a Pydantic schema to what the API accepts.
- Sampling parameters (`temperature`, `top_p`, `top_k`) are rejected on API version 2026-10-21, so
  this adapter never sends them; depth is controlled with `output_config.effort`.
- Prompt caching: `cache_control: {"type": "ephemeral"}` on the system block (stable prefix).
- Usage: `input_tokens` excludes cache reads/writes, reported separately.
- `stop_reason == "refusal"` is a safety decline.
"""

from __future__ import annotations

import base64
import time
from collections.abc import AsyncIterator
from typing import Any, cast

import anthropic
from anthropic import AsyncAnthropic
from anthropic.types import Message, MessageParam
from pydantic import BaseModel

from app.clients.llm.base import (
    ImagePart,
    LLMMessage,
    LLMProviderError,
    LLMRequest,
    LLMUsage,
    ProviderName,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
    StreamEnd,
    StreamEvent,
    StructuredResponse,
    TextDelta,
    parse_output,
)


class AnthropicProvider:
    def __init__(self, client: AsyncAnthropic) -> None:
        self._client = client

    @classmethod
    def from_api_key(cls, api_key: str, *, max_retries: int = 1) -> AnthropicProvider:
        return cls(AsyncAnthropic(api_key=api_key, max_retries=max_retries))

    @property
    def name(self) -> str:
        return ProviderName.ANTHROPIC.value

    def _params(self, request: LLMRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [_message(m) for m in request.messages],
            "timeout": request.timeout_s,
        }
        return params

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        output_config: dict[str, Any] = {
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(output_type)}
        }
        if request.effort:
            output_config["effort"] = request.effort
        started = time.perf_counter()
        try:
            message = await self._client.messages.create(
                **self._params(request), output_config=cast(Any, output_config)
            )
        except anthropic.APIError as exc:
            raise _map_error(exc, request) from exc
        latency_ms = _ms(started)
        usage = _usage(message)
        if message.stop_reason == "refusal":
            raise ProviderRefusalError(
                self.name, request.model, "model declined (refusal)", usage, message._request_id
            )
        raw = "".join(b.text for b in message.content if b.type == "text")
        parsed, error = parse_output(raw, output_type)
        return StructuredResponse(
            model=request.model,
            provider=self.name,
            raw_text=raw,
            parsed=parsed,
            validation_error=error,
            usage=usage,
            latency_ms=latency_ms,
            request_id=message._request_id,
            stop_reason=message.stop_reason,
        )

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        started = time.perf_counter()
        try:
            async with self._client.messages.stream(**self._params(request)) as stream:
                async for text in stream.text_stream:
                    yield TextDelta(text)
                final = await stream.get_final_message()
                request_id = stream.request_id
        except anthropic.APIError as exc:
            raise _map_error(exc, request) from exc
        yield StreamEnd(
            model=request.model,
            provider=self.name,
            usage=_usage(final),
            latency_ms=_ms(started),
            request_id=request_id,
            stop_reason=final.stop_reason,
        )

    async def close(self) -> None:
        await self._client.close()


def _message(message: LLMMessage) -> MessageParam:
    content: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, ImagePart):
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": part.media_type,
                        "data": base64.b64encode(part.data).decode("ascii"),
                    },
                }
            )
        else:
            content.append({"type": "text", "text": part.text})
    return cast(MessageParam, {"role": message.role, "content": content})


def _usage(message: Message) -> LLMUsage:
    u = message.usage
    return LLMUsage(
        input_tokens=u.input_tokens,
        cached_input_tokens=u.cache_read_input_tokens or 0,
        cache_write_tokens=u.cache_creation_input_tokens or 0,
        output_tokens=u.output_tokens,
    )


def _map_error(exc: anthropic.APIError, request: LLMRequest) -> LLMProviderError:
    provider = ProviderName.ANTHROPIC.value
    request_id = getattr(exc, "request_id", None)
    if isinstance(exc, anthropic.APIConnectionError | anthropic.RateLimitError):
        return ProviderUnavailableError(
            provider, request.model, type(exc).__name__, request_id=request_id
        )
    if isinstance(exc, anthropic.APIStatusError):
        message = f"{exc.status_code} {type(exc).__name__}"
        if exc.status_code >= 500 or exc.status_code in (408, 409):
            return ProviderUnavailableError(provider, request.model, message, request_id=request_id)
        return ProviderRejectedError(provider, request.model, message, request_id=request_id)
    return ProviderUnavailableError(provider, request.model, type(exc).__name__)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
