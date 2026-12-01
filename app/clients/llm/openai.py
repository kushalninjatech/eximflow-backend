"""OpenAI adapter (official `openai` SDK, pinned in uv.lock), Responses API.

Verified against openai 3.61.0 and https://developers.openai.com/api/docs/guides/structured-outputs:
- Structured output: `responses.create(..., text={"format": {"type": "json_schema", "name": ...,
  "schema": ..., "strict": True}})`; the text is in `response.output_text`.
- Usage: `usage.input_tokens` INCLUDES `usage.input_tokens_details.cached_tokens`; we subtract.
  `output_tokens` includes reasoning tokens (billed as output).
- GPT-6.2 reasoning models: the docs say to omit `temperature`; the router only passes a
  temperature for models whose config says `supports_temperature: true`.
- Refusals arrive as an output content item of type `refusal`.
"""

from __future__ import annotations

import base64
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any, cast

import openai
from openai import AsyncOpenAI
from openai.types.responses import Response, ResponseUsage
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
    TextPart,
    ToolResultPart,
    ToolSpec,
    TurnEvent,
    parse_output,
    unsupported_turn,
)
from app.clients.llm.schema import strict_json_schema


class OpenAIProvider:
    def __init__(self, client: AsyncOpenAI) -> None:
        self._client = client

    @classmethod
    def from_api_key(cls, api_key: str, *, max_retries: int = 1) -> OpenAIProvider:
        return cls(AsyncOpenAI(api_key=api_key, max_retries=max_retries))

    @property
    def name(self) -> str:
        return ProviderName.OPENAI.value

    def _params(self, request: LLMRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "instructions": request.system,
            "input": [_message(m) for m in request.messages],
            "max_output_tokens": request.max_tokens,
            # Routes requests with the same prefix to the same cache (prompt caching is automatic).
            "prompt_cache_key": request.task,
            "store": False,
            "timeout": request.timeout_s,
        }
        if request.temperature is not None:
            params["temperature"] = request.temperature
        if request.effort:
            params["reasoning"] = {"effort": request.effort}
        return params

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        text_format = {
            "format": {
                "type": "json_schema",
                "name": request.schema_name.replace(".", "_")[:64],
                "schema": strict_json_schema(output_type),
                "strict": True,
            }
        }
        started = time.perf_counter()
        try:
            response = await self._client.responses.create(
                **self._params(request), text=cast(Any, text_format)
            )
        except openai.APIError as exc:
            raise _map_error(exc, request) from exc
        latency_ms = _ms(started)
        usage = _usage(response.usage)
        if _refused(response):
            raise ProviderRefusalError(
                self.name, request.model, "model declined (refusal)", usage, response._request_id
            )
        raw = response.output_text
        parsed, error = parse_output(raw, output_type)
        return StructuredResponse(
            model=request.model,
            provider=self.name,
            raw_text=raw,
            parsed=parsed,
            validation_error=error,
            usage=usage,
            latency_ms=latency_ms,
            request_id=response._request_id,
            stop_reason=response.status,
        )

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        started = time.perf_counter()
        final: Response | None = None
        request_id: str | None = None
        try:
            stream = await self._client.responses.create(**self._params(request), stream=True)
            request_id = stream.response.headers.get("x-request-id")
            async for event in stream:
                if event.type == "response.output_text.delta":
                    yield TextDelta(event.delta)
                elif event.type == "response.completed":
                    final = event.response
        except openai.APIError as exc:
            raise _map_error(exc, request) from exc
        yield StreamEnd(
            model=request.model,
            provider=self.name,
            usage=_usage(final.usage if final else None),
            latency_ms=_ms(started),
            request_id=request_id,
            stop_reason=final.status if final else None,
        )

    def stream_turn(
        self, request: LLMRequest, tools: Sequence[ToolSpec], *, tools_enabled: bool
    ) -> AsyncIterator[TurnEvent]:
        # TODO(verify): tool use on this provider for Purser (ADR 0058); Claude only for now.
        return unsupported_turn(self.name, request.model)

    async def close(self) -> None:
        await self._client.close()


def _message(message: LLMMessage) -> dict[str, Any]:
    if message.role == "assistant":
        return {"role": "assistant", "content": message.text}
    content: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, ImagePart):
            data = base64.b64encode(part.data).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:{part.media_type};base64,{data}",
                    "detail": "auto",
                }
            )
        elif isinstance(part, TextPart | ToolResultPart):
            text = part.text if isinstance(part, TextPart) else part.content
            content.append({"type": "input_text", "text": text})
    return {"role": "user", "content": content}


def _refused(response: Response) -> bool:
    for item in response.output:
        if item.type == "message":
            for content in item.content:
                if content.type == "refusal":
                    return True
    return False


def _usage(usage: ResponseUsage | None) -> LLMUsage:
    if usage is None:
        return LLMUsage()
    details = usage.input_tokens_details
    cached = details.cached_tokens or 0
    # TODO(verify): `cache_write_tokens` appeared in the SDK's usage model; we assume, like
    # `cached_tokens`, it is part of `input_tokens`. Its price is "0" in tasks.yaml until verified.
    written = getattr(details, "cache_write_tokens", None) or 0
    return LLMUsage(
        input_tokens=max(usage.input_tokens - cached - written, 0),
        cached_input_tokens=cached,
        cache_write_tokens=written,
        output_tokens=usage.output_tokens,
    )


def _map_error(exc: openai.APIError, request: LLMRequest) -> LLMProviderError:
    provider = ProviderName.OPENAI.value
    request_id = getattr(exc, "request_id", None)
    if isinstance(exc, openai.APIConnectionError | openai.RateLimitError):
        return ProviderUnavailableError(
            provider, request.model, type(exc).__name__, request_id=request_id
        )
    if isinstance(exc, openai.APIStatusError):
        message = f"{exc.status_code} {type(exc).__name__}"
        if exc.status_code >= 500 or exc.status_code in (408, 409):
            return ProviderUnavailableError(provider, request.model, message, request_id=request_id)
        return ProviderRejectedError(provider, request.model, message, request_id=request_id)
    return ProviderUnavailableError(provider, request.model, type(exc).__name__)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
