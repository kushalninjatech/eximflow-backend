"""Google Gemini adapter (official `google-genai` SDK, pinned in uv.lock).

Verified against google-genai 3.6.1 (`google/genai/types.py`, `models.py`):
- `client.aio.models.generate_content(model=..., contents=[Content...],
  config=GenerateContentConfig(system_instruction=..., response_mime_type="application/json",
  response_json_schema=..., max_output_tokens=..., temperature=...))`.
- Usage: `usage_metadata.prompt_token_count` includes `cached_content_token_count`; thinking tokens
  (`thoughts_token_count`) are billed as output.
- Errors: `google.genai.errors.ClientError` (4xx) / `ServerError` (5xx), both with `.code`.
- Response schema: Gemini's constrained decoding caps schema complexity (HTTP 400 "too many states
  for serving"); array counts, long enums, numeric bounds and `anyOf` branches add states
  (ai.google.dev/gemini-api/docs/structured-output, read 2026-12-09). We send only the structure
  (`decoding_json_schema`) and validate the full model ourselves (#625).
- Implicit context caching is automatic on Gemini models; no request flag needed.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from app.clients.llm.base import (
    BatchItem,
    BatchPoll,
    BatchSubmission,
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
    ToolSpec,
    TurnEvent,
    parse_output,
    unsupported_batch,
    unsupported_turn,
)
from app.clients.llm.schema import decoding_json_schema, strict_json_schema

_REFUSAL_FINISH = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


class GoogleProvider:
    def __init__(self, client: genai.Client) -> None:
        self._client = client

    @classmethod
    def from_api_key(cls, api_key: str) -> GoogleProvider:
        return cls(genai.Client(api_key=api_key))

    @property
    def name(self) -> str:
        return ProviderName.GOOGLE.value

    def _config(
        self, request: LLMRequest, output_type: type[BaseModel] | None
    ) -> types.GenerateContentConfig:
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_tokens,
            temperature=request.temperature,
            http_options=types.HttpOptions(timeout=int(request.timeout_s * 1000)),
        )
        if output_type is not None:
            config.response_mime_type = "application/json"
            # Structure only: Gemini rejects our full bounds as "too many states" (#625); the
            # Pydantic model still validates every bound in `parse_output`.
            config.response_json_schema = decoding_json_schema(strict_json_schema(output_type))
        return config

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        started = time.perf_counter()
        try:
            response = await self._client.aio.models.generate_content(
                model=request.model,
                contents=[_content(m) for m in request.messages],
                config=self._config(request, output_type),
            )
        except genai_errors.APIError as exc:
            raise _map_error(exc, request) from exc
        latency_ms = _ms(started)
        usage = _usage(response.usage_metadata)
        if _refused(response):
            raise ProviderRefusalError(
                self.name, request.model, "model declined (safety)", usage, response.response_id
            )
        raw = response.text or ""
        parsed, error = parse_output(raw, output_type)
        finish = _finish_reason(response)
        return StructuredResponse(
            model=request.model,
            provider=self.name,
            raw_text=raw,
            parsed=parsed,
            validation_error=error,
            usage=usage,
            latency_ms=latency_ms,
            request_id=response.response_id,
            stop_reason=finish,
        )

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        started = time.perf_counter()
        usage = LLMUsage()
        request_id: str | None = None
        finish: str | None = None
        try:
            stream = await self._client.aio.models.generate_content_stream(
                model=request.model,
                contents=[_content(m) for m in request.messages],
                config=self._config(request, None),
            )
            async for chunk in stream:
                if chunk.text:
                    yield TextDelta(chunk.text)
                if chunk.usage_metadata is not None:
                    usage = _usage(chunk.usage_metadata)
                request_id = chunk.response_id or request_id
                finish = _finish_reason(chunk) or finish
        except genai_errors.APIError as exc:
            raise _map_error(exc, request) from exc
        yield StreamEnd(
            model=request.model,
            provider=self.name,
            usage=usage,
            latency_ms=_ms(started),
            request_id=request_id,
            stop_reason=finish,
        )

    def stream_turn(
        self, request: LLMRequest, tools: Sequence[ToolSpec], *, tools_enabled: bool
    ) -> AsyncIterator[TurnEvent]:
        # TODO(verify): tool use on this provider for Purser (ADR 0058); Claude only for now.
        return unsupported_turn(self.name, request.model)

    async def submit_batch(
        self, items: Sequence[BatchItem], output_type: type[BaseModel]
    ) -> BatchSubmission:
        # TODO(verify): Gemini batch mode (google-genai `client.aio.batches`) before routing
        # batch tasks here; Gemini models carry no `batch_price_factor` until then.
        raise unsupported_batch(self.name, items[0].request.model if items else "")

    async def collect_batch[T: BaseModel](
        self, batch_id: str, model: str, output_type: type[T]
    ) -> BatchPoll[T]:
        raise unsupported_batch(self.name, model)

    async def close(self) -> None:
        await self._client.aio.aclose()


def _content(message: LLMMessage) -> types.Content:
    parts: list[types.Part] = []
    for part in message.parts:
        if isinstance(part, ImagePart):
            parts.append(types.Part.from_bytes(data=part.data, mime_type=part.media_type))
        elif isinstance(part, TextPart):
            parts.append(types.Part(text=part.text))
    return types.Content(role="model" if message.role == "assistant" else "user", parts=parts)


def _finish_reason(response: types.GenerateContentResponse) -> str | None:
    if response.candidates and response.candidates[0].finish_reason is not None:
        reason = response.candidates[0].finish_reason
        return str(reason.value if hasattr(reason, "value") else reason)
    return None


def _refused(response: types.GenerateContentResponse) -> bool:
    if response.prompt_feedback is not None and response.prompt_feedback.block_reason:
        return True
    return (_finish_reason(response) or "") in _REFUSAL_FINISH


def _usage(meta: types.GenerateContentResponseUsageMetadata | None) -> LLMUsage:
    if meta is None:
        return LLMUsage()
    cached = meta.cached_content_token_count or 0
    prompt = meta.prompt_token_count or 0
    return LLMUsage(
        input_tokens=max(prompt - cached, 0),
        cached_input_tokens=cached,
        output_tokens=(meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
    )


def _map_error(exc: genai_errors.APIError, request: LLMRequest) -> LLMProviderError:
    provider = ProviderName.GOOGLE.value
    message = f"{exc.code} {type(exc).__name__}"
    if isinstance(exc, genai_errors.ServerError) or exc.code in (408, 429):
        return ProviderUnavailableError(provider, request.model, message)
    return ProviderRejectedError(provider, request.model, message)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
