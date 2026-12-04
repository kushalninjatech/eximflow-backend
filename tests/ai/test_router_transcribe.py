"""Transcribe mode (ADR 0013 amendment, AG1.5): speech to text through the `SpeechToText` port.

AI on: the fake speech provider answers, the run records the audio hash and per-minute cost.
AI off: `AIFeatureDisabledError` before any row or provider call.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.router.batch import AudioInput
from app.ai.router.router import Reason, RunContext
from app.ai.schemas.transcript import Transcript
from app.clients.speech.base import (
    ProviderRejectedError,
    ProviderUnavailableError,
    SpeechSegment,
)
from app.clients.speech.fake import FakeTranscript
from app.core.ai_features import AIFeature
from app.core.constants import SPEECH_TIER, AIRunStatus, LLMCallPurpose, LLMCallStatus
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from tests.ai.router_ext_support import ExtHarness, ext_config, make_ext, transcribe_task
from tests.ai_switches import StubFeatures

META = RunContext(workflow="voice", node="transcribe", input_refs={"voice_note": "vn-1"})
AUDIO = AudioInput(
    data=b"OggS" + b"\x00" * 64_000,
    media_type="audio/ogg",
    duration_s=Decimal("42"),
    language_hints=("hi-Latn", "en"),
)
NOTE = FakeTranscript(
    text="Al Noor wants a sortex report on every cumin order.",
    duration_s=Decimal("41.5"),
    language="en",
    segments=(SpeechSegment(0, 41_500, "Al Noor wants a sortex report on every cumin order."),),
)


async def transcribe(h: ExtHarness, ctx: TenantContext, **kw: Any) -> Any:
    return await h.router.transcribe(ctx, "note_transcribe", audio=AUDIO, meta=META, **kw)


async def test_transcript_comes_back_with_per_minute_cost_and_a_hashed_audio_ref(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("in",))
    h.speech["speechco"].push("note_transcribe", NOTE)
    result = await transcribe(h, tenant_a)

    assert result.ok
    assert isinstance(result.output, Transcript)
    assert result.output.text.startswith("Al Noor")
    assert result.output.duration_s == Decimal("41.5")
    assert result.output.segments[0].end_ms == 41_500
    assert (result.model, result.provider) == ("stt-1", "speechco")
    # 41.5 s at $0.006 per minute.
    assert result.cost_usd == Decimal("0.00415000")

    (_, create) = next(iter(h.recorder.runs.values()))
    assert create.tier == SPEECH_TIER
    assert create.input_refs == {
        "voice_note": "vn-1",
        "mode": "transcribe",
        "audio_sha256": hashlib.sha256(AUDIO.data).hexdigest(),
    }
    (finish,) = h.recorder.finished.values()
    assert finish.status is AIRunStatus.SUCCEEDED
    assert finish.cost_usd == Decimal("0.00415000")
    # Only metadata in ai_runs.output: the transcript text goes to the caller, not the run row.
    assert finish.output == {
        "language": "en",
        "duration_s": "41.5",
        "segments": 1,
        "characters": len(NOTE.text),
    }
    (call,) = h.calls()
    assert (call.status, call.purpose, call.model) == (
        LLMCallStatus.OK,
        LLMCallPurpose.PRIMARY,
        "stt-1",
    )
    assert call.input_tokens == call.output_tokens == 0
    assert call.cost_usd == Decimal("0.00415000")
    request = h.speech["speechco"].calls[0]
    assert request.language_hints == ("hi-Latn", "en")
    assert request.prompt.startswith("Transcribe a voice note.")
    assert request.media_type == "audio/ogg"


async def test_speech_provider_failure_falls_back_to_the_next_speech_model(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.speech["speechco"].push(
        "note_transcribe", ProviderUnavailableError("speechco", "stt-1", "503")
    )
    h.speech["otherspeech"].push("note_transcribe", NOTE)
    result = await transcribe(h, tenant_a)
    assert result.ok
    assert result.model == "stt-2"
    # 41.5 s at $0.012 per minute.
    assert result.cost_usd == Decimal("0.00830000")
    assert [c.status for c in h.calls()] == [LLMCallStatus.UNAVAILABLE, LLMCallStatus.OK]
    assert [c.purpose for c in h.calls()] == [LLMCallPurpose.PRIMARY, LLMCallPurpose.FALLBACK]


async def test_in_region_cell_never_sends_audio_to_a_global_speech_model(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("in",))
    h.speech["speechco"].push(
        "note_transcribe", ProviderUnavailableError("speechco", "stt-1", "503")
    )
    result = await transcribe(h, tenant_a)
    assert result.status is AIRunStatus.DEFERRED
    assert ("stt-2", Reason.REGION_NOT_ALLOWED) in [
        (a.model, a.detail) for a in result.attempts if a.status is None
    ]
    assert h.speech["otherspeech"].calls == []


async def test_no_speech_model_in_the_cells_regions_needs_review(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("eu",))
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (AIRunStatus.NEEDS_REVIEW, Reason.REGION_NOT_ALLOWED)
    assert h.provider_calls() == 0


async def test_no_speech_vendor_configured_defers_to_the_manual_path(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, speech=())
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (
        AIRunStatus.DEFERRED,
        Reason.PROVIDERS_UNAVAILABLE,
    )
    assert [a.detail for a in result.attempts] == ["not_configured", "not_configured"]


async def test_audio_over_the_cost_ceiling_is_not_sent(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    cfg = ext_config(note_transcribe=transcribe_task(cost_ceiling_usd=Decimal("0.001")))
    h = make_ext(tmp_path, cfg)
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (AIRunStatus.NEEDS_REVIEW, Reason.OVER_COST_CEILING)
    assert h.provider_calls() == 0


async def test_budget_exhausted_defers(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path, daily_budget=Decimal("0.001"))
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (AIRunStatus.DEFERRED, Reason.BUDGET_EXHAUSTED)
    assert h.provider_calls() == 0


async def test_rejected_audio_needs_review(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    for name, model in (("speechco", "stt-1"), ("otherspeech", "stt-2")):
        h.speech[name].push("note_transcribe", ProviderRejectedError(name, model, "bad audio"))
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (AIRunStatus.NEEDS_REVIEW, Reason.NO_VALID_OUTPUT)
    assert {c.status for c in h.calls()} == {LLMCallStatus.REJECTED}


async def test_rate_limit_defers_before_any_call(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path, rpm=0)
    result = await transcribe(h, tenant_a)
    assert (result.status, result.reason) == (AIRunStatus.DEFERRED, Reason.RATE_LIMITED)
    assert h.provider_calls() == 0


async def test_transcribe_refuses_other_tasks(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="not a transcribe task"):
        await h.router.transcribe(tenant_a, "intake_classify", audio=AUDIO, meta=META)


def test_audio_input_is_validated() -> None:
    with pytest.raises(ValueError, match="empty"):
        AudioInput(b"", "audio/ogg", Decimal(1))
    with pytest.raises(ValueError, match="positive"):
        AudioInput(b"x", "audio/ogg", Decimal(0))


async def test_ai_off_transcribe_raises_before_any_provider_call_or_row(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, features=StubFeatures(off={AIFeature.SMART_INBOX}))
    h.speech["speechco"].push("note_transcribe", NOTE)
    with pytest.raises(AIFeatureDisabledError) as caught:
        await transcribe(h, tenant_a)
    assert caught.value.feature == "smart_inbox"
    assert h.provider_calls() == 0
    assert h.recorder.runs == {}


async def test_a_router_error_marks_the_run_failed(
    tmp_path: Path, tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_ext(tmp_path)

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setattr(h.router, "_transcribe", boom)
    with pytest.raises(RuntimeError):
        await transcribe(h, tenant_a)
    assert [f.status for f in h.recorder.finished.values()] == [AIRunStatus.FAILED]
