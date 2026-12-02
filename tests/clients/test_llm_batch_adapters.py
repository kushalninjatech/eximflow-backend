"""Batch mode of the real adapters against recorded HTTP exchanges (MockTransport; no network).

Shapes follow the providers' docs as verified 2026-12-02 (see the adapters' module docstrings):
Anthropic Message Batches and the OpenAI Batch API over `/v1/responses`.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import openai
import pytest

from app.clients.llm.anthropic import AnthropicProvider
from app.clients.llm.base import (
    BatchItem,
    BatchItemOutcome,
    BatchState,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
)
from app.clients.llm.google import GoogleProvider
from app.clients.llm.jev import JevProvider
from app.clients.llm.openai import OpenAIProvider
from tests.clients.test_llm_adapters import (
    GOOD,
    Decision,
    anthropic_message,
    openai_response,
    request,
)

ITEMS = [
    BatchItem("0190a1b2c3d4e5f60718293a4b5c6d7e", request("claude-haiku-5-5", effort="low")),
    BatchItem("0190a1b2c3d4e5f60718293a4b5c6d7f", request("claude-haiku-5-5", effort="low")),
]
BATCH_ID = "msgbatch_01HkcTjaV5uDC8jWR4ZsDV8d"
RESULTS_URL = f"https://api.anthropic.com/v1/messages/batches/{BATCH_ID}/results"


# ================================================================ Anthropic


def anthropic_batch(status: str = "in_progress") -> dict[str, Any]:
    ended = status == "ended"
    return {
        "id": BATCH_ID,
        "type": "message_batch",
        "processing_status": status,
        "request_counts": {
            "processing": 0 if ended else 2,
            "succeeded": 1 if ended else 0,
            "errored": 1 if ended else 0,
            "canceled": 0,
            "expired": 0,
        },
        "created_at": "2026-12-02T01:00:00Z",
        "expires_at": "2026-12-03T01:00:00Z",
        "ended_at": "2026-12-02T01:20:00Z" if ended else None,
        "cancel_initiated_at": None,
        "archived_at": None,
        "results_url": RESULTS_URL if ended else None,
    }


def jsonl(*lines: dict[str, Any]) -> bytes:
    return ("\n".join(json.dumps(line) for line in lines) + "\n").encode()


class AnthropicBatchServer:
    """Answers the three batch endpoints like the API does, recording requests."""

    def __init__(self, results: bytes = b"", *, polls_in_progress: int = 0) -> None:
        self.results = results
        self.polls_in_progress = polls_in_progress
        self.requests: list[httpx2.Request] = []

    def __call__(self, req: httpx2.Request) -> httpx2.Response:
        self.requests.append(req)
        path = req.url.path
        if req.method == "POST" and path == "/v1/messages/batches":
            return httpx2.Response(200, headers={"request-id": "req_b1"}, json=anthropic_batch())
        if req.method == "GET" and path == f"/v1/messages/batches/{BATCH_ID}":
            if self.polls_in_progress:
                self.polls_in_progress -= 1
                return httpx2.Response(200, json=anthropic_batch("in_progress"))
            return httpx2.Response(200, json=anthropic_batch("ended"))
        if req.method == "GET" and path == f"/v1/messages/batches/{BATCH_ID}/results":
            return httpx2.Response(200, content=self.results)
        return httpx2.Response(404, json={"type": "error", "error": {"type": "not_found_error"}})


def anthropic_provider(handler: Any) -> AnthropicProvider:
    client = anthropic.AsyncAnthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider(client)


async def test_anthropic_submit_sends_structured_requests_with_our_custom_ids() -> None:
    server = AnthropicBatchServer()
    submission = await anthropic_provider(server).submit_batch(ITEMS, Decision)

    assert (submission.provider, submission.model) == ("anthropic", "claude-haiku-5-5")
    assert (submission.batch_id, submission.request_id) == (BATCH_ID, "req_b1")
    body = json.loads(server.requests[0].content)
    assert [r["custom_id"] for r in body["requests"]] == [i.custom_id for i in ITEMS]
    params = body["requests"][0]["params"]
    assert params["model"] == "claude-haiku-5-5"
    assert params["output_config"]["format"]["type"] == "json_schema"
    assert params["output_config"]["effort"] == "low"
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    # Client options never leak into the batch body; batches reject streaming, fast mode,
    # server-side fallbacks and sampling parameters (API version 2026-10-21).
    for forbidden in ("timeout", "stream", "speed", "fallbacks", "temperature", "tools"):
        assert forbidden not in params


async def test_anthropic_collect_reports_in_progress_until_the_batch_ends() -> None:
    server = AnthropicBatchServer(polls_in_progress=1)
    provider = anthropic_provider(server)
    poll = await provider.collect_batch(BATCH_ID, "claude-haiku-5-5", Decision)
    assert poll.state is BatchState.IN_PROGRESS
    assert poll.results == ()


async def test_anthropic_collect_maps_every_result_type() -> None:
    message = anthropic_message(GOOD)
    results = jsonl(
        {"custom_id": "a", "result": {"type": "succeeded", "message": message}},
        {
            "custom_id": "b",
            "result": {"type": "succeeded", "message": anthropic_message('{"label": 5}')},
        },
        {
            "custom_id": "c",
            "result": {"type": "succeeded", "message": anthropic_message("", stop="refusal")},
        },
        {
            "custom_id": "d",
            "result": {
                "type": "errored",
                "error": {
                    "type": "error",
                    "error": {"type": "invalid_request_error", "message": "bad"},
                    "request_id": "req_d",
                },
            },
        },
        {
            "custom_id": "e",
            "result": {
                "type": "errored",
                "error": {
                    "type": "error",
                    "error": {"type": "overloaded_error", "message": "busy"},
                },
            },
        },
        {"custom_id": "f", "result": {"type": "expired"}},
        {"custom_id": "g", "result": {"type": "canceled"}},
    )
    poll = await anthropic_provider(AnthropicBatchServer(results)).collect_batch(
        BATCH_ID, "claude-haiku-5-5", Decision
    )
    assert poll.state is BatchState.ENDED
    by_id = {r.custom_id: r for r in poll.results}

    ok = by_id["a"]
    assert ok.outcome is BatchItemOutcome.SUCCEEDED
    assert ok.response is not None
    assert ok.response.parsed == Decision(label="rfq", urgent=False, confidence=0.9)
    assert (ok.response.usage.input_tokens, ok.response.usage.cached_input_tokens) == (100, 300)
    assert ok.response.request_id == "msg_1"

    invalid = by_id["b"]
    assert invalid.outcome is BatchItemOutcome.SUCCEEDED
    assert invalid.response is not None
    assert invalid.response.parsed is None
    assert invalid.response.validation_error

    refused = by_id["c"]
    assert refused.outcome is BatchItemOutcome.FAILED
    assert isinstance(refused.error, ProviderRefusalError)
    assert refused.error.usage.output_tokens == 20  # refusals are billed

    rejected = by_id["d"]
    assert isinstance(rejected.error, ProviderRejectedError)
    assert rejected.error.request_id == "req_d"
    assert isinstance(by_id["e"].error, ProviderUnavailableError)
    assert by_id["f"].outcome is BatchItemOutcome.EXPIRED
    assert by_id["g"].outcome is BatchItemOutcome.CANCELED


async def test_anthropic_batch_http_errors_map_to_provider_errors() -> None:
    def overloaded(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error"}})

    def gone(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"type": "error", "error": {"type": "not_found_error"}})

    with pytest.raises(ProviderUnavailableError):
        await anthropic_provider(overloaded).submit_batch(ITEMS, Decision)
    with pytest.raises(ProviderRejectedError):
        await anthropic_provider(gone).collect_batch(BATCH_ID, "claude-haiku-5-5", Decision)


async def test_anthropic_empty_batch_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="at least one"):
        await anthropic_provider(AnthropicBatchServer()).submit_batch([], Decision)


# ================================================================ OpenAI

OPENAI_BATCH = "batch_6912ab"
INPUT_FILE = "file-in-1"
OUTPUT_FILE = "file-out-1"
ERROR_FILE = "file-err-1"
OPENAI_ITEMS = [BatchItem(i.custom_id, request("gpt-6-luna", effort="low")) for i in ITEMS]


def openai_batch(status: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": OPENAI_BATCH,
        "object": "batch",
        "endpoint": "/v1/responses",
        "input_file_id": INPUT_FILE,
        "completion_window": "24h",
        "status": status,
        "created_at": 1764637200,
        "output_file_id": None,
        "error_file_id": None,
        "request_counts": {"total": 2, "completed": 0, "failed": 0},
    }
    base.update(kw)
    return base


def output_line(custom_id: str, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
    return {
        "id": f"batch_req_{custom_id}",
        "custom_id": custom_id,
        "response": {"status_code": status, "request_id": f"req_{custom_id}", "body": body},
        "error": None,
    }


class OpenAIBatchServer:
    def __init__(self, batch: dict[str, Any], files: dict[str, bytes] | None = None) -> None:
        self.batch = batch
        self.files = files or {}
        self.requests: list[httpx2.Request] = []

    def __call__(self, req: httpx2.Request) -> httpx2.Response:
        self.requests.append(req)
        path = req.url.path
        if req.method == "POST" and path == "/v1/files":
            return httpx2.Response(
                200,
                json={
                    "id": INPUT_FILE,
                    "object": "file",
                    "bytes": len(req.content),
                    "created_at": 1764637200,
                    "filename": "batch.jsonl",
                    "purpose": "batch",
                    "status": "processed",
                    "expires_at": 1764810000,
                },
            )
        if req.method == "POST" and path == "/v1/batches":
            return httpx2.Response(
                200, headers={"x-request-id": "req_ob"}, json=openai_batch("validating")
            )
        if req.method == "GET" and path == f"/v1/batches/{OPENAI_BATCH}":
            return httpx2.Response(200, json=self.batch)
        for file_id, content in self.files.items():
            if req.method == "GET" and path == f"/v1/files/{file_id}/content":
                return httpx2.Response(200, content=content)
        return httpx2.Response(404, json={"error": {"message": "not found"}})


def openai_provider(handler: Any) -> OpenAIProvider:
    client = openai.AsyncOpenAI(
        api_key="test",
        max_retries=0,
        http_client=openai.DefaultAsyncHttpx2Client(transport=httpx2.MockTransport(handler)),
    )
    return OpenAIProvider(client)


async def test_openai_submit_uploads_jsonl_then_creates_a_24h_batch() -> None:
    server = OpenAIBatchServer(openai_batch("validating"))
    submission = await openai_provider(server).submit_batch(OPENAI_ITEMS, Decision)

    assert (submission.provider, submission.batch_id, submission.request_id) == (
        "openai",
        OPENAI_BATCH,
        "req_ob",
    )
    upload, create = server.requests
    assert upload.url.path == "/v1/files"
    raw = upload.content.decode()
    assert 'name="purpose"' in raw
    assert "batch" in raw
    assert 'name="expires_after[seconds]"' in raw
    lines = [json.loads(line) for line in raw.splitlines() if line.startswith('{"custom_id"')]
    assert [line["custom_id"] for line in lines] == [i.custom_id for i in OPENAI_ITEMS]
    first = lines[0]
    assert (first["method"], first["url"]) == ("POST", "/v1/responses")
    body = first["body"]
    assert body["model"] == "gpt-6-luna"
    assert body["store"] is False
    assert body["text"]["format"]["type"] == "json_schema"
    assert body["text"]["format"]["strict"] is True
    assert body["text"]["format"]["name"] == "decision_v1"
    assert body["reasoning"] == {"effort": "low"}
    assert "timeout" not in body
    created = json.loads(create.content)
    assert created["input_file_id"] == INPUT_FILE
    assert created["endpoint"] == "/v1/responses"
    assert created["completion_window"] == "24h"
    assert created["output_expires_after"] == {"anchor": "created_at", "seconds": 604800}
    assert created["metadata"] == {"task": "t"}


@pytest.mark.parametrize("status", ["validating", "in_progress", "finalizing", "cancelling"])
async def test_openai_collect_waits_while_the_batch_runs(status: str) -> None:
    poll = await openai_provider(OpenAIBatchServer(openai_batch(status))).collect_batch(
        OPENAI_BATCH, "gpt-6-luna", Decision
    )
    assert poll.state is BatchState.IN_PROGRESS


async def test_openai_collect_reads_output_and_error_files() -> None:
    ok, invalid, refused, rejected, busy, expired = (f"id{i}" for i in range(6))
    output = jsonl(
        output_line(ok, openai_response(GOOD)),
        output_line(invalid, openai_response('{"label": 1}')),
        output_line(refused, openai_response(refusal=True)),
    )
    errors = jsonl(
        output_line(rejected, {"error": {"type": "invalid_request_error"}}, status=400),
        output_line(busy, {"error": {"type": "server_error"}}, status=500),
        {
            "id": "batch_req_x",
            "custom_id": expired,
            "response": None,
            "error": {"code": "batch_expired", "message": "expired"},
        },
    )
    server = OpenAIBatchServer(
        openai_batch("completed", output_file_id=OUTPUT_FILE, error_file_id=ERROR_FILE),
        {OUTPUT_FILE: output, ERROR_FILE: errors},
    )
    poll = await openai_provider(server).collect_batch(OPENAI_BATCH, "gpt-6-luna", Decision)
    assert poll.state is BatchState.ENDED
    by_id = {r.custom_id: r for r in poll.results}
    good = by_id[ok]
    assert good.response is not None
    assert good.response.parsed == Decision(label="rfq", urgent=False, confidence=0.9)
    # input_tokens include cached ones on OpenAI; normalised to uncached + cached.
    assert (good.response.usage.input_tokens, good.response.usage.cached_input_tokens) == (300, 200)
    assert good.response.request_id == f"req_{ok}"
    bad = by_id[invalid]
    assert bad.response is not None
    assert bad.response.parsed is None
    assert isinstance(by_id[refused].error, ProviderRefusalError)
    assert isinstance(by_id[rejected].error, ProviderRejectedError)
    assert isinstance(by_id[busy].error, ProviderUnavailableError)
    assert by_id[expired].outcome is BatchItemOutcome.EXPIRED
    assert poll.missing is BatchItemOutcome.EXPIRED


async def test_openai_failed_batch_fails_every_unreported_item() -> None:
    batch = openai_batch(
        "failed", errors={"object": "list", "data": [{"code": "invalid_json", "line": 1}]}
    )
    poll = await openai_provider(OpenAIBatchServer(batch)).collect_batch(
        OPENAI_BATCH, "gpt-6-luna", Decision
    )
    assert poll.state is BatchState.ENDED
    assert poll.missing is BatchItemOutcome.FAILED
    assert isinstance(poll.missing_error, ProviderRejectedError)
    assert "invalid_json" in poll.missing_error.message


async def test_openai_cancelled_batch_reports_unlisted_items_as_canceled() -> None:
    poll = await openai_provider(OpenAIBatchServer(openai_batch("cancelled"))).collect_batch(
        OPENAI_BATCH, "gpt-6-luna", Decision
    )
    assert poll.missing is BatchItemOutcome.CANCELED


async def test_openai_batch_http_errors_map_to_provider_errors() -> None:
    def limited(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, json={"error": {"message": "slow down"}})

    with pytest.raises(ProviderUnavailableError):
        await openai_provider(limited).submit_batch(OPENAI_ITEMS, Decision)
    with pytest.raises(ProviderRejectedError):
        await openai_provider(OpenAIBatchServer(openai_batch("x"))).collect_batch(
            "batch_unknown", "gpt-6-luna", Decision
        )
    with pytest.raises(ValueError, match="at least one"):
        await openai_provider(limited).submit_batch([], Decision)


# ================================================================ adapters without batch


async def test_google_and_jev_refuse_batches() -> None:
    from google import genai

    google = GoogleProvider(genai.Client(api_key="test"))
    jev = JevProvider.from_api_key("test", "https://jev.invalid/v1")
    for provider in (google, jev):
        with pytest.raises(ProviderRejectedError, match="batch mode is not supported"):
            await provider.submit_batch(ITEMS, Decision)
        with pytest.raises(ProviderRejectedError, match="batch mode is not supported"):
            await provider.collect_batch("b", "m", Decision)
    await jev.close()
