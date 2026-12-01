"""Tool turns (Purser's planner, ADR 0058) on the provider port: Anthropic wire shape, the fake,
and adapters without tool use."""

from __future__ import annotations

from typing import Any

import httpx2
import pytest

from app.clients.llm.anthropic import _message
from app.clients.llm.base import (
    LLMMessage,
    ProviderBlocksPart,
    ProviderRejectedError,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    ToolSpec,
    TurnEnd,
)
from app.clients.llm.fake import FakeLLMProvider, FakeReply
from tests.clients.test_llm_adapters import (
    Capture,
    anthropic_message,
    anthropic_provider,
    google_provider,
    openai_provider,
    request,
    sse,
)

TOOL = ToolSpec(
    "get_shipment",
    "One shipment.",
    {"type": "object", "properties": {"shipment_id": {"type": "string"}}},
)


def _tool_stream() -> bytes:
    start = anthropic_message("")
    start["content"] = []
    return sse(
        [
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
                    "delta": {"type": "text_delta", "text": "Checking."},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "get_shipment",
                        "input": {},
                    },
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": '{"shipment_id": "s-1"}'},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                    "usage": {"output_tokens": 12},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
    )


@pytest.mark.parametrize("enabled", [True, False])
async def test_anthropic_tool_turn_streams_text_and_returns_tool_calls(enabled: bool) -> None:
    cap = Capture()

    def handler(r: Any) -> httpx2.Response:
        cap.take(r)
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=_tool_stream()
        )

    provider = anthropic_provider(handler)
    out = [
        e
        async for e in provider.stream_turn(request(effort="medium"), [TOOL], tools_enabled=enabled)
    ]
    assert [e.text for e in out if isinstance(e, TextDelta)] == ["Checking."]
    end = out[-1]
    assert isinstance(end, TurnEnd)
    assert end.tool_calls == (ToolCallPart("toolu_1", "get_shipment", {"shipment_id": "s-1"}),)
    assert end.stop_reason == "tool_use"
    body = cap.bodies[0]
    assert body["tools"][0]["name"] == "get_shipment"
    assert body["tool_choice"] == {"type": "auto" if enabled else "none"}
    assert body["output_config"] == {"effort": "medium"}
    assert body["stream"] is True
    # The assistant turn carries the provider's own blocks to echo back unchanged.
    blocks = next(p for p in end.assistant.parts if isinstance(p, ProviderBlocksPart))
    assert [b["type"] for b in blocks.blocks] == ["text", "tool_use"]


def test_anthropic_message_conversion_of_tool_parts() -> None:
    call = ToolCallPart("toolu_1", "get_shipment", {"shipment_id": "s-1"})
    assistant = LLMMessage("assistant", (TextPart("Checking."), call))
    assert _message(assistant)["content"] == [  # type: ignore[index]
        {"type": "text", "text": "Checking."},
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "get_shipment",
            "input": {"shipment_id": "s-1"},
        },
    ]
    result = LLMMessage("user", (ToolResultPart("toolu_1", "{}", is_error=True),))
    assert _message(result)["content"] == [  # type: ignore[index]
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "{}", "is_error": True}
    ]


def test_anthropic_own_blocks_are_echoed_back_verbatim() -> None:
    raw = ({"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "x"})
    msg = LLMMessage("assistant", (ProviderBlocksPart("anthropic", raw), TextPart("x")))
    assert _message(msg)["content"] == list(raw)  # type: ignore[index]
    other = LLMMessage("assistant", (ProviderBlocksPart("openai", raw), TextPart("x")))
    assert _message(other)["content"] == [{"type": "text", "text": "x"}]  # type: ignore[index]


async def test_adapters_without_tool_use_reject_so_the_router_falls_back() -> None:
    for provider in (
        openai_provider(lambda r: httpx2.Response(500)),
        google_provider(lambda r: None),
    ):
        with pytest.raises(ProviderRejectedError):
            async for _ in provider.stream_turn(request(), [TOOL], tools_enabled=True):
                pass


async def test_fake_tool_turn_records_tools_and_deterministic_ids() -> None:
    fake = FakeLLMProvider(provider_name="anthropic")
    fake.push("t", FakeReply(output="hi", tool_calls=[("get_shipment", {"shipment_id": "a"})]))
    fake.push("t", lambda req: FakeReply(output=f"saw {len(req.messages)}"))
    first = [e async for e in fake.stream_turn(request(task="t"), [TOOL], tools_enabled=True)]
    end = first[-1]
    assert isinstance(end, TurnEnd)
    assert end.tool_calls[0].id == "call_1_0"
    assert end.stop_reason == "tool_use"
    second = [e async for e in fake.stream_turn(request(task="t"), [TOOL], tools_enabled=False)]
    assert isinstance(second[0], TextDelta)
    assert second[0].text == "saw 1"
    assert fake.calls[1].tools == ("get_shipment",)
    assert fake.calls[1].tools_enabled is False


def test_message_text_includes_tool_results_and_exposes_calls() -> None:
    call = ToolCallPart("c", "n", {})
    msg = LLMMessage("user", (TextPart("a"), ToolResultPart("c", "b")))
    assert msg.text == "a\nb"
    assert LLMMessage("assistant", (call,)).tool_calls == (call,)
