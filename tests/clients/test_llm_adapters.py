"""Provider adapters against mocked HTTP (SDK transports swapped for MockTransport; no network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

import anthropic
import httpx
import httpx2
import openai
import pytest
from google import genai
from google.genai import types as gtypes
from pydantic import BaseModel, ConfigDict, Field

from app.clients.llm.anthropic import AnthropicProvider
from app.clients.llm.base import (
    ImagePart,
    LLMMessage,
    LLMRequest,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
    StreamEnd,
    TextDelta,
)
from app.clients.llm.google import GoogleProvider
from app.clients.llm.jev import JevProvider, answers_to_output, jev_questions
from app.clients.llm.openai import OpenAIProvider
from app.clients.llm.schema import strict_json_schema


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Literal["rfq", "order"]
    urgent: bool
    note: str | None = None
    confidence: float = Field(default=0, ge=0, le=1)


GOOD = '{"label": "rfq", "urgent": false, "note": null, "confidence": 0.9}'


def request(model: str = "m-1", **kw: Any) -> LLMRequest:
    base: dict[str, Any] = {
        "task": "t",
        "model": model,
        "system": "Classify.",
        "messages": (LLMMessage.user("hello"),),
        "max_tokens": 256,
        "timeout_s": 10,
        "schema_name": "decision.v1",
    }
    base.update(kw)
    return LLMRequest(**base)


type Handler = Callable[[Any], Any]


class Capture:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []

    def take(self, req: Any) -> dict[str, Any]:
        body = json.loads(req.content) if req.content else {}
        self.bodies.append(body)
        self.headers.append(dict(req.headers))
        return body


# ================================================================ Anthropic


def anthropic_message(text: str = GOOD, stop: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 50,
        },
    }


def anthropic_provider(handler: Handler) -> AnthropicProvider:
    client = anthropic.AsyncAnthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider(client)


async def test_anthropic_structured_call_shape_and_usage() -> None:
    cap = Capture()

    def handler(req: httpx2.Request) -> httpx2.Response:
        cap.take(req)
        return httpx2.Response(200, headers={"request-id": "req_a"}, json=anthropic_message())

    provider = anthropic_provider(handler)
    img = LLMMessage("user", (ImagePart("image/png", b"\x89PNG"),))
    resp = await provider.complete_structured(
        request(effort="low", temperature=0.3, messages=(LLMMessage.user("hi"), img)), Decision
    )

    body = cap.bodies[0]
    assert body["model"] == "m-1"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["effort"] == "low"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "temperature" not in body
    assert "tools" not in body
    assert body["messages"][1]["content"][0]["source"]["type"] == "base64"
    assert resp.parsed == Decision(label="rfq", urgent=False, confidence=0.9)
    assert resp.request_id == "req_a"
    assert (resp.usage.input_tokens, resp.usage.cached_input_tokens) == (100, 300)
    assert (resp.usage.cache_write_tokens, resp.usage.output_tokens) == (50, 20)
    assert resp.provider == "anthropic"
    assert resp.stop_reason == "end_turn"


async def test_anthropic_invalid_json_is_returned_not_raised() -> None:
    provider = anthropic_provider(
        lambda r: httpx2.Response(200, json=anthropic_message('{"label": 1}'))
    )
    resp = await provider.complete_structured(request(), Decision)
    assert resp.parsed is None
    assert resp.validation_error
    assert "label" in resp.validation_error


async def test_anthropic_refusal_raises_refusal_with_usage() -> None:
    provider = anthropic_provider(
        lambda r: httpx2.Response(200, json=anthropic_message("", "refusal"))
    )
    with pytest.raises(ProviderRefusalError) as exc:
        await provider.complete_structured(request(), Decision)
    assert exc.value.usage.input_tokens == 100


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (500, ProviderUnavailableError),
        (529, ProviderUnavailableError),
        (429, ProviderUnavailableError),
        (400, ProviderRejectedError),
        (401, ProviderRejectedError),
        (404, ProviderRejectedError),
    ],
)
async def test_anthropic_http_errors_are_mapped(status: int, error: type[Exception]) -> None:
    body = {"type": "error", "error": {"type": "x", "message": "nope"}}
    provider = anthropic_provider(lambda r: httpx2.Response(status, json=body))
    with pytest.raises(error):
        await provider.complete_structured(request(), Decision)


async def test_anthropic_connection_error_is_unavailable() -> None:
    def handler(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    with pytest.raises(ProviderUnavailableError):
        await anthropic_provider(handler).complete_structured(request(), Decision)


def sse(events: list[tuple[str, dict[str, Any]]]) -> bytes:
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


async def test_anthropic_streams_text_then_usage() -> None:
    start = anthropic_message("")
    start["content"] = []
    events = [
        ("message_start", {"type": "message_start", "message": start}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hel"},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "lo"},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 2},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    provider = anthropic_provider(
        lambda r: httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(events)
        )
    )
    out = [e async for e in provider.stream_text(request())]
    assert [e.text for e in out if isinstance(e, TextDelta)] == ["Hel", "lo"]
    end = out[-1]
    assert isinstance(end, StreamEnd)
    assert end.usage.output_tokens == 2


# ================================================================ OpenAI


def openai_response(text: str = GOOD, *, refusal: bool = False) -> dict[str, Any]:
    content: dict[str, Any] = (
        {"type": "refusal", "refusal": "no"}
        if refusal
        else {"type": "output_text", "text": text, "annotations": []}
    )
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": "gpt-6-luna",
        "output": [
            {
                "type": "message",
                "id": "m",
                "status": "completed",
                "role": "assistant",
                "content": [content],
            }
        ],
        "usage": {
            "input_tokens": 500,
            "input_tokens_details": {"cached_tokens": 200},
            "output_tokens": 40,
            "output_tokens_details": {"reasoning_tokens": 10},
            "total_tokens": 540,
        },
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
    }


def openai_provider(handler: Handler) -> OpenAIProvider:
    client = openai.AsyncOpenAI(
        api_key="test",
        max_retries=0,
        http_client=openai.DefaultAsyncHttpx2Client(transport=httpx2.MockTransport(handler)),
    )
    return OpenAIProvider(client)


async def test_openai_structured_call_shape_and_usage() -> None:
    cap = Capture()

    def handler(req: httpx2.Request) -> httpx2.Response:
        cap.take(req)
        return httpx2.Response(200, headers={"x-request-id": "req_o"}, json=openai_response())

    msgs = (
        LLMMessage.user("hi"),
        LLMMessage.assistant("prev"),
        LLMMessage("user", (ImagePart("image/jpeg", b"j"),)),
    )
    resp = await openai_provider(handler).complete_structured(
        request(effort="low", temperature=0.2, messages=msgs), Decision
    )

    body = cap.bodies[0]
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["strict"] is True
    assert fmt["name"] == "decision_v1"
    assert fmt["schema"]["additionalProperties"] is False
    assert set(fmt["schema"]["required"]) == {"label", "urgent", "note", "confidence"}
    assert body["instructions"] == "Classify."
    assert body["reasoning"] == {"effort": "low"}
    assert body["temperature"] == 0.2
    assert body["store"] is False
    assert "tools" not in body
    assert body["input"][1] == {"role": "assistant", "content": "prev"}
    assert body["input"][2]["content"][0]["image_url"].startswith("data:image/jpeg;base64,")
    assert resp.parsed is not None
    assert resp.parsed.label == "rfq"
    assert (resp.usage.input_tokens, resp.usage.cached_input_tokens, resp.usage.output_tokens) == (
        300,
        200,
        40,
    )
    assert resp.request_id == "req_o"


async def test_openai_omits_temperature_when_none() -> None:
    cap = Capture()

    def handler(req: httpx2.Request) -> httpx2.Response:
        cap.take(req)
        return httpx2.Response(200, json=openai_response())

    await openai_provider(handler).complete_structured(request(), Decision)
    assert "temperature" not in cap.bodies[0]
    assert "reasoning" not in cap.bodies[0]


async def test_openai_refusal() -> None:
    provider = openai_provider(lambda r: httpx2.Response(200, json=openai_response(refusal=True)))
    with pytest.raises(ProviderRefusalError):
        await provider.complete_structured(request(), Decision)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (503, ProviderUnavailableError),
        (429, ProviderUnavailableError),
        (400, ProviderRejectedError),
    ],
)
async def test_openai_http_errors_are_mapped(status: int, error: type[Exception]) -> None:
    provider = openai_provider(lambda r: httpx2.Response(status, json={"error": {"message": "x"}}))
    with pytest.raises(error):
        await provider.complete_structured(request(), Decision)


async def test_openai_streams_text() -> None:
    done = openai_response()
    events = [
        (
            "response.output_text.delta",
            {
                "type": "response.output_text.delta",
                "delta": "Hi ",
                "item_id": "m",
                "output_index": 0,
                "content_index": 0,
                "sequence_number": 1,
                "logprobs": [],
            },
        ),
        (
            "response.output_text.delta",
            {
                "type": "response.output_text.delta",
                "delta": "there",
                "item_id": "m",
                "output_index": 0,
                "content_index": 0,
                "sequence_number": 2,
                "logprobs": [],
            },
        ),
        (
            "response.completed",
            {"type": "response.completed", "response": done, "sequence_number": 3},
        ),
    ]
    provider = openai_provider(
        lambda r: httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(events)
        )
    )
    out = [e async for e in provider.stream_text(request())]
    assert "".join(e.text for e in out if isinstance(e, TextDelta)) == "Hi there"
    end = out[-1]
    assert isinstance(end, StreamEnd)
    assert end.usage.cached_input_tokens == 200


# ================================================================ Google


def gemini_response(text: str = GOOD, finish: str = "STOP", **extra: Any) -> dict[str, Any]:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}
        ],
        "usageMetadata": {
            "promptTokenCount": 400,
            "cachedContentTokenCount": 100,
            "candidatesTokenCount": 30,
            "thoughtsTokenCount": 12,
        },
        "responseId": "rid-1",
        **extra,
    }


def google_provider(handler: Handler) -> GoogleProvider:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = genai.Client(api_key="test", http_options=gtypes.HttpOptions(httpx_async_client=http))
    return GoogleProvider(client)


async def test_google_structured_call_shape_and_usage() -> None:
    cap = Capture()

    def handler(req: httpx.Request) -> httpx.Response:
        cap.take(req)
        assert req.url.path.endswith("/models/gemini-x:generateContent")
        return httpx.Response(200, json=gemini_response())

    msgs = (
        LLMMessage.user("hi"),
        LLMMessage.assistant("prev"),
        LLMMessage("user", (ImagePart("image/png", b"p"),)),
    )
    resp = await google_provider(handler).complete_structured(
        request("gemini-x", temperature=0.0, messages=msgs), Decision
    )

    body = cap.bodies[0]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["additionalProperties"] is False
    assert config["maxOutputTokens"] == 256
    assert config["temperature"] == 0.0
    assert body["systemInstruction"]["parts"][0]["text"] == "Classify."
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert "inlineData" in body["contents"][2]["parts"][0]
    assert "tools" not in body
    assert resp.parsed is not None
    assert resp.parsed.urgent is False
    assert (resp.usage.input_tokens, resp.usage.cached_input_tokens, resp.usage.output_tokens) == (
        300,
        100,
        42,
    )
    assert resp.request_id == "rid-1"


@pytest.mark.parametrize(
    "payload",
    [
        gemini_response("", "SAFETY"),
        gemini_response(GOOD, promptFeedback={"blockReason": "SAFETY"}),
    ],
)
async def test_google_safety_block_is_a_refusal(payload: dict[str, Any]) -> None:
    provider = google_provider(lambda r: httpx.Response(200, json=payload))
    with pytest.raises(ProviderRefusalError):
        await provider.complete_structured(request(), Decision)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (500, ProviderUnavailableError),
        (429, ProviderUnavailableError),
        (400, ProviderRejectedError),
        (403, ProviderRejectedError),
    ],
)
async def test_google_http_errors_are_mapped(status: int, error: type[Exception]) -> None:
    body = {"error": {"code": status, "message": "x", "status": "X"}}
    provider = google_provider(lambda r: httpx.Response(status, json=body))
    with pytest.raises(error):
        await provider.complete_structured(request(), Decision)


async def test_google_streams_text() -> None:
    chunks = [gemini_response("Hel"), gemini_response("lo")]
    payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks).encode()
    provider = google_provider(
        lambda r: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=payload
        )
    )
    out = [e async for e in provider.stream_text(request())]
    assert "".join(e.text for e in out if isinstance(e, TextDelta)) == "Hello"
    end = out[-1]
    assert isinstance(end, StreamEnd)
    assert end.request_id == "rid-1"


# ================================================================ Jev


def jev_provider(handler: Handler) -> JevProvider:
    client = httpx.AsyncClient(
        base_url="https://api.typesafe.test/v1/",
        headers={"Authorization": "Bearer k"},
        transport=httpx.MockTransport(handler),
    )
    return JevProvider(client)


async def test_jev_builds_questions_and_maps_answers() -> None:
    cap = Capture()

    def handler(req: httpx.Request) -> httpx.Response:
        cap.take(req)
        assert req.url.path == "/v1/systemone"
        assert req.headers["authorization"] == "Bearer k"
        return httpx.Response(
            200,
            headers={"x-request-id": "jev-1"},
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "label": {
                        "type": "choice",
                        "choice": "order",
                        "confidence": 0.82,
                        "probabilities": {"rfq": 0.1, "order": 0.9},
                    },
                    "urgent": {"type": "noul", "noul": 0.2},
                },
                "usage": {"input_tokens": 50, "output_tokens": 3},
            },
        )

    resp = await jev_provider(handler).complete_structured(request("jev-latest"), Decision)

    body = cap.bodies[0]
    assert body["model"] == "jev-latest"
    assert body["state"] == "hello"
    assert body["questions"]["label"]["type"] == "choice"
    assert set(body["questions"]["label"]["criteria"]) == {"rfq", "order"}
    assert body["questions"]["urgent"]["type"] == "noul"
    assert "note" not in body["questions"]
    assert "confidence" not in body["questions"]
    assert resp.parsed == Decision(label="order", urgent=False, confidence=0.6)
    assert resp.model == "jev-1.14.0"
    assert resp.request_id == "jev-1"
    assert resp.usage.input_tokens == 50


async def test_jev_rejects_schemas_it_cannot_answer() -> None:
    class FreeText(BaseModel):
        summary: str

    with pytest.raises(ProviderRejectedError, match="not a Jev decision"):
        await jev_provider(lambda r: httpx.Response(200)).complete_structured(request(), FreeText)


async def test_jev_rejects_images() -> None:
    msgs = (LLMMessage("user", (ImagePart("image/png", b"x"),)),)
    with pytest.raises(ProviderRejectedError, match="images"):
        await jev_provider(lambda r: httpx.Response(200)).complete_structured(
            request(messages=msgs), Decision
        )


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (500, ProviderUnavailableError),
        (429, ProviderUnavailableError),
        (401, ProviderRejectedError),
    ],
)
async def test_jev_http_errors_are_mapped(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await jev_provider(lambda r: httpx.Response(status)).complete_structured(
            request(), Decision
        )


async def test_jev_malformed_body_is_rejected() -> None:
    with pytest.raises(ProviderRejectedError, match="malformed"):
        await jev_provider(lambda r: httpx.Response(200, json={"x": 1})).complete_structured(
            request(), Decision
        )


async def test_jev_network_error_is_unavailable() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(ProviderUnavailableError):
        await jev_provider(handler).complete_structured(request(), Decision)


async def test_jev_does_not_stream() -> None:
    with pytest.raises(ProviderRejectedError):
        _ = [e async for e in jev_provider(lambda r: httpx.Response(200)).stream_text(request())]


def test_jev_criteria_come_from_field_metadata() -> None:
    class WithCriteria(BaseModel):
        kind: Literal["a", "b"] = Field(
            json_schema_extra={"jev_criteria": {"a": "first", "b": "second"}}
        )

    questions = jev_questions(WithCriteria, request())
    assert questions["kind"]["criteria"] == {"a": "first", "b": "second"}
    assert answers_to_output(WithCriteria, {"kind": "junk"}) == {}


# ================================================================ schema helper


def test_strict_schema_closes_nested_objects() -> None:
    class Inner(BaseModel):
        x: int = 1

    class Outer(BaseModel):
        inner: Inner
        items: list[Inner]

    schema = strict_json_schema(Outer)
    inner = schema["$defs"]["Inner"]
    assert inner["additionalProperties"] is False
    assert inner["required"] == ["x"]
    assert "default" not in inner["properties"]["x"]
    assert schema["required"] == ["inner", "items"]
