"""Speech-to-text port: the scripted fake and the factory (no vendor adapter until owner decision 3)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.clients.speech.base import ProviderUnavailableError, TranscriptionRequest
from app.clients.speech.factory import (
    FAKE_PROVIDER,
    build_speech_providers,
    close_speech_providers,
    get_speech_providers,
)
from app.clients.speech.fake import DEFAULT_TEXT, FakeSpeechToText, FakeTranscript
from app.core.config import Settings, get_settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError


def stt_request(
    task: str = "voice_transcribe", model: str = "stt-1", size: int = 48_000
) -> TranscriptionRequest:
    return TranscriptionRequest(
        task=task,
        model=model,
        audio=b"\x00" * size,
        media_type="audio/ogg",
        prompt="Trade vocabulary.",
        timeout_s=30,
    )


async def test_fake_answers_scripted_transcripts_per_task_and_model() -> None:
    fake = FakeSpeechToText()
    fake.push("voice_transcribe", FakeTranscript("first", Decimal("3")))
    fake.push("voice_transcribe@stt-2", FakeTranscript("model specific", Decimal("4"), "de"))
    specific = await fake.transcribe(stt_request(model="stt-2"))
    general = await fake.transcribe(stt_request())
    assert (specific.text, specific.language, specific.duration_s) == (
        "model specific",
        "de",
        Decimal("4"),
    )
    assert (general.text, general.provider, general.model) == ("first", "fake", "stt-1")
    assert general.segments[0].end_ms == 3000
    assert general.request_id == "fake-stt-2"
    assert len(fake.calls) == 2


async def test_fake_raises_scripted_errors() -> None:
    fake = FakeSpeechToText().push(
        "voice_transcribe", ProviderUnavailableError("fake", "stt-1", "503")
    )
    with pytest.raises(ProviderUnavailableError):
        await fake.transcribe(stt_request())


async def test_fake_default_bills_the_audio_length() -> None:
    reply = await FakeSpeechToText().transcribe(stt_request(size=48_000))
    assert (reply.text, reply.duration_s) == (DEFAULT_TEXT, Decimal(3))
    tiny = await FakeSpeechToText().transcribe(stt_request(size=10))
    assert tiny.duration_s == Decimal(1)


async def test_fake_close() -> None:
    fake = FakeSpeechToText()
    await fake.close()
    assert fake.closed


def test_live_mode_has_no_vendor_until_the_owner_chooses_one() -> None:
    assert build_speech_providers(Settings(speech_provider_mode="live")) == {}


def test_fake_mode_registers_the_fake_in_development() -> None:
    providers = build_speech_providers(Settings(speech_provider_mode="fake"))
    assert list(providers) == [FAKE_PROVIDER]
    assert isinstance(providers[FAKE_PROVIDER], FakeSpeechToText)


def test_fake_mode_is_refused_in_production() -> None:
    settings = Settings(speech_provider_mode="fake", app_env=AppEnv.PRODUCTION)
    with pytest.raises(ConfigError, match="speech provider mode"):
        build_speech_providers(settings)


def test_unknown_mode_is_refused() -> None:
    with pytest.raises(ConfigError, match="speech provider mode"):
        build_speech_providers(Settings(speech_provider_mode="whisperish"))


async def test_cached_providers_are_closed_and_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    get_speech_providers.cache_clear()
    monkeypatch.setenv("SPEECH_PROVIDER_MODE", "fake")
    try:
        providers = get_speech_providers()
        fake = providers[FAKE_PROVIDER]
        assert isinstance(fake, FakeSpeechToText)
        await close_speech_providers()
        assert fake.closed
        assert get_speech_providers.cache_info().currsize == 0
        await close_speech_providers()  # nothing cached: a no-op
    finally:
        get_settings.cache_clear()
        get_speech_providers.cache_clear()
