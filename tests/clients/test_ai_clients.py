"""Fakes and factories for the AI clients: LLM, embeddings, budget store, tracing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from google import genai
from google.genai import types as gtypes
from pydantic import BaseModel, SecretStr

from app.clients.budget.base import BudgetStoreUnavailableError
from app.clients.budget.factory import build_budget_store
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.embeddings.base import EmbeddingDocument, EmbeddingError
from app.clients.embeddings.factory import build_embeddings
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.embeddings.google import GoogleEmbeddings, document_text, query_text
from app.clients.embeddings.sparse import HASH_SPACE, encode_sparse, tokenize
from app.clients.llm.base import (
    LLMMessage,
    LLMRequest,
    LLMUsage,
    ProviderRejectedError,
    StreamEnd,
    TextDelta,
)
from app.clients.llm.factory import build_llm_providers
from app.clients.llm.fake import FakeLLMProvider, FakeReply, estimate_tokens
from app.clients.llmtrace.base import GenerationEvent, NoopTracer
from app.clients.llmtrace.factory import build_llm_tracer
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.llmtrace.langfuse import LangfuseTracer
from app.core import clock
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, app_env=AppEnv.TEST, **kw)  # type: ignore[call-arg]


class Out(BaseModel):
    x: int


def req(task: str = "t", model: str = "m") -> LLMRequest:
    return LLMRequest(
        task=task,
        model=model,
        system="s",
        messages=(LLMMessage.user("hello world"),),
        max_tokens=10,
        timeout_s=1,
    )


# ---------------------------------------------------------------- fake LLM


async def test_fake_llm_scripts_per_task_and_model_and_records_calls() -> None:
    fake = FakeLLMProvider(provider_name="anthropic")
    fake.push("t", {"x": 1}).push("t@special", {"x": 2})

    special = await fake.complete_structured(req(model="special"), Out)
    plain = await fake.complete_structured(req(), Out)

    assert special.parsed == Out(x=2)
    assert plain.parsed == Out(x=1)
    assert [c.request.model for c in fake.calls] == ["special", "m"]
    assert fake.calls[0].output_type == "Out"
    assert plain.usage.input_tokens == estimate_tokens("s" + "hello world")


async def test_fake_llm_errors_raw_text_and_defaults() -> None:
    fake = FakeLLMProvider()
    fake.push(
        "t",
        ProviderRejectedError("fake", "m", "nope"),
        "{bad",
        FakeReply(output={"x": 3}, usage=LLMUsage(output_tokens=9)),
    )
    with pytest.raises(ProviderRejectedError):
        await fake.complete_structured(req(), Out)
    bad = await fake.complete_structured(req(), Out)
    assert bad.parsed is None
    assert bad.raw_text == "{bad"
    good = await fake.complete_structured(req(), Out)
    assert good.usage == LLMUsage(output_tokens=9)
    with pytest.raises(ProviderRejectedError, match="no scripted reply"):
        await fake.complete_structured(req(), Out)
    fake.default = lambda r: {"x": 4}
    assert (await fake.complete_structured(req(), Out)).parsed == Out(x=4)


async def test_fake_llm_streams_chunks() -> None:
    fake = FakeLLMProvider().push("t", FakeReply(chunks=["a", "b"]), FakeReply(output="whole"))
    first = [e async for e in fake.stream_text(req())]
    assert [e.text for e in first if isinstance(e, TextDelta)] == ["a", "b"]
    assert isinstance(first[-1], StreamEnd)
    second = [e async for e in fake.stream_text(req())]
    assert [e.text for e in second if isinstance(e, TextDelta)] == ["whole"]
    await fake.close()
    assert fake.closed


async def test_fake_llm_stream_raises_scripted_error() -> None:
    fake = FakeLLMProvider().push("t", ProviderRejectedError("fake", "m", "x"))
    with pytest.raises(ProviderRejectedError):
        _ = [e async for e in fake.stream_text(req())]


def test_parse_output_tolerates_code_fences() -> None:
    from app.clients.llm.base import parse_output

    assert parse_output('```json\n{"x": 5}\n```', Out)[0] == Out(x=5)
    assert parse_output("```\n", Out)[0] is None


# ---------------------------------------------------------------- LLM factory


def test_llm_factory_builds_only_configured_providers() -> None:
    providers = build_llm_providers(
        settings(anthropic_api_key=SecretStr("a"), google_api_key=SecretStr("g"))
    )
    assert set(providers) == {"anthropic", "google"}
    assert {p.name for p in providers.values()} == {"anthropic", "google"}


def test_llm_factory_all_keys() -> None:
    providers = build_llm_providers(
        settings(
            anthropic_api_key=SecretStr("a"),
            openai_api_key=SecretStr("o"),
            google_api_key=SecretStr("g"),
            jev_api_key=SecretStr("j"),
        )
    )
    assert set(providers) == {"anthropic", "openai", "google", "jev"}


def test_llm_factory_without_keys_is_empty() -> None:
    assert build_llm_providers(settings()) == {}


def test_llm_factory_fake_mode_only_in_dev_and_test() -> None:
    fakes = build_llm_providers(settings(llm_provider_mode="fake"))
    assert set(fakes) == {"anthropic", "openai", "google", "jev"}
    assert all(isinstance(p, FakeLLMProvider) for p in fakes.values())
    prod = Settings(_env_file=None, app_env=AppEnv.PRODUCTION, llm_provider_mode="fake")  # type: ignore[call-arg]
    with pytest.raises(ConfigError, match="LLM provider mode"):
        build_llm_providers(prod)


# ---------------------------------------------------------------- embeddings


def test_sparse_tokenizer_is_unicode_aware() -> None:
    assert tokenize("Invoice INV-001 for CUMIN") == ["invoice", "inv", "001", "for", "cumin"]
    assert tokenize("\uff21\uff22\uff23") == ["abc"]  # NFKC folds full-width letters
    assert tokenize("مرحبا بكم") == ["مرحبا", "بكم"]
    assert tokenize("集装箱号") == ["集装", "装箱", "箱号"]


def test_sparse_vector_counts_terms_deterministically() -> None:
    a = encode_sparse("cumin cumin seeds")
    assert a == encode_sparse("CUMIN cumin Seeds")
    assert sorted(a.values) == [1.0, 2.0]
    assert all(0 <= i < HASH_SPACE for i in a.indices)
    assert list(a.indices) == sorted(a.indices)
    assert encode_sparse("").indices == ()


async def test_fake_embeddings_are_deterministic_unit_vectors() -> None:
    emb = FakeEmbeddings(dimensions=16)
    (v1,) = await emb.embed_documents([EmbeddingDocument("bill of lading draft")])
    v2 = await emb.embed_query("bill of lading draft")
    assert v1 == v2
    assert len(v1) == 16
    assert sum(x * x for x in v1) == pytest.approx(1.0)
    assert emb.calls == 2
    assert emb.model == "fake-embedding"
    assert emb.dimensions == 16
    await emb.close()


def google_embeddings(handler: Any, dims: int = 4) -> GoogleEmbeddings:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = genai.Client(api_key="k", http_options=gtypes.HttpOptions(httpx_async_client=http))
    return GoogleEmbeddings(client, model="gemini-embedding-2", dimensions=dims)


async def test_google_embeddings_send_one_content_per_input_with_task_prefixes() -> None:
    seen: list[dict[str, Any]] = []

    def handler(r: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(r.content)
        seen.append(body)
        n = len(body["requests"]) if "requests" in body else 1
        return httpx.Response(200, json={"embeddings": [{"values": [0.5, 0.5, 0.5, 0.5]}] * n})

    emb = google_embeddings(handler)
    vectors = await emb.embed_documents(
        [EmbeddingDocument("a", title="BL"), EmbeddingDocument("b")]
    )
    query = await emb.embed_query("where is my container")

    assert len(vectors) == 2
    assert query == [0.5] * 4
    dumped = str(seen)
    assert document_text(EmbeddingDocument("a", title="BL")) == "title: BL | text: a"
    assert "title: none | text: b" in dumped
    assert query_text("where is my container") in dumped
    assert emb.model == "gemini-embedding-2"
    assert emb.dimensions == 4


async def test_google_embeddings_check_dimensions_and_errors() -> None:
    wrong = google_embeddings(
        lambda r: httpx.Response(200, json={"embeddings": [{"values": [1.0]}]})
    )
    with pytest.raises(EmbeddingError, match="dims"):
        await wrong.embed_query("x")
    failing = google_embeddings(
        lambda r: httpx.Response(500, json={"error": {"code": 500, "message": "x"}})
    )
    with pytest.raises(EmbeddingError):
        await failing.embed_query("x")


def test_embeddings_factory() -> None:
    assert isinstance(
        build_embeddings(settings(embedding_provider="fake", embedding_dimensions=8)),
        FakeEmbeddings,
    )
    assert isinstance(
        build_embeddings(settings(embedding_provider="google", google_api_key=SecretStr("k"))),
        GoogleEmbeddings,
    )
    with pytest.raises(ConfigError):
        build_embeddings(settings(embedding_provider="google"))  # no key


# ---------------------------------------------------------------- budget store


async def test_memory_budget_store_counts_and_expires() -> None:
    store = MemoryBudgetStore()
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    with clock.frozen_at(t0):
        assert await store.incr("k", 5, 60) == 5
        assert await store.incr("k", 2, 60) == 7
        assert await store.get("k") == 7
        clock.advance(timedelta(seconds=61))
        assert await store.get("k") == 0
        assert await store.incr("k", 1, 60) == 1
    store.healthy = False
    with pytest.raises(BudgetStoreUnavailableError):
        await store.get("k")
    await store.close()


def test_budget_store_factory() -> None:
    assert isinstance(build_budget_store(settings(ai_budget_store="memory")), MemoryBudgetStore)
    from app.clients.budget.redis import RedisBudgetStore

    assert isinstance(build_budget_store(settings(ai_budget_store="redis")), RedisBudgetStore)
    prod = Settings(_env_file=None, app_env=AppEnv.PRODUCTION, ai_budget_store="memory")  # type: ignore[call-arg]
    with pytest.raises(ConfigError):
        build_budget_store(prod)


# ---------------------------------------------------------------- tracing


def event(**kw: Any) -> GenerationEvent:
    base: dict[str, Any] = {
        "trace_id": "t" * 32,
        "run_id": uuid.uuid4(),
        "name": "intake_classify",
        "model": "m",
        "provider": "p",
        "status": "ok",
        "usage": LLMUsage(input_tokens=3, output_tokens=2),
        "cost_usd": Decimal("0.00001"),
        "latency_ms": 12,
        "metadata": {"tenant_id": "x"},
        "input": "prompt body",
        "output": "reply body",
    }
    base.update(kw)
    return GenerationEvent(**base)


def test_noop_and_recording_tracers() -> None:
    run_id = uuid.uuid4()
    assert NoopTracer().trace_id_for(run_id) == run_id.hex
    NoopTracer().record_generation(event())
    rec = RecordingTracer()
    rec.record_generation(event())
    assert len(rec.events) == 1


class StubObservation:
    def __init__(self) -> None:
        self.ended = False

    def end(self) -> None:
        self.ended = True


class StubLangfuse:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.observations: list[StubObservation] = []
        self.shut = False

    def start_observation(self, **kw: Any) -> StubObservation:
        self.calls.append(kw)
        obs = StubObservation()
        self.observations.append(obs)
        return obs

    def shutdown(self) -> None:
        self.shut = True


async def test_langfuse_tracer_records_a_generation_without_content_by_default() -> None:
    stub = StubLangfuse()
    tracer = LangfuseTracer(cast(Any, stub))
    run_id = uuid.uuid4()
    trace_id = tracer.trace_id_for(run_id)
    assert len(trace_id) == 32
    assert trace_id == tracer.trace_id_for(run_id)

    tracer.record_generation(event(trace_id=trace_id, error="boom"))

    (call,) = stub.calls
    assert call["as_type"] == "generation"
    assert call["trace_context"] == {"trace_id": trace_id}
    assert call["input"] is None
    assert call["output"] is None
    assert call["usage_details"] == {
        "input": 3,
        "input_cached": 0,
        "input_cache_write": 0,
        "output": 2,
    }
    assert call["cost_details"] == {"total": 0.00001}
    assert call["metadata"]["tenant_id"] == "x"
    assert call["level"] == "ERROR"
    assert stub.observations[0].ended
    await tracer.close()
    assert stub.shut


def test_langfuse_tracer_captures_content_only_when_enabled() -> None:
    stub = StubLangfuse()
    LangfuseTracer(cast(Any, stub), capture_content=True).record_generation(event())
    assert stub.calls[0]["input"] == "prompt body"
    assert stub.calls[0]["level"] == "DEFAULT"


def test_tracer_factory() -> None:
    assert isinstance(build_llm_tracer(settings()), NoopTracer)
    tracer = build_llm_tracer(
        settings(
            llm_tracing="langfuse",
            langfuse_public_key=SecretStr("pk"),
            langfuse_secret_key=SecretStr("sk"),
            langfuse_base_url="http://127.0.0.1:1",
        )
    )
    assert isinstance(tracer, LangfuseTracer)
    tracer._client.shutdown()
    with pytest.raises(ConfigError):
        build_llm_tracer(settings(llm_tracing="langfuse"))
