"""Speech-to-text port (ADR 0004; ADR 0013 amendment, AG1.5). Vendor-free.

`SpeechToText.transcribe` turns one audio clip into text with its language, timed segments and the
billed duration. The router reaches it only for `transcribe` tasks (e.g. `voice_transcribe`, ADR
0210 §7), under the task's AI switch, budget, cell regions and `ai_runs` records.

No vendor adapter exists yet: the provider is the owner's decision 3 (ADR 0210 §14), to be chosen
after a 200-note synthetic eval, with in-region processing for EU/IN cells. Until then only the
fake exists and `SPEECH_PROVIDER_MODE=live` configures no provider, so transcription degrades the
way an unconfigured LLM provider does (the router defers and the person types the note).

Adapters raise the LLM port's provider errors (`ProviderUnavailableError` for transient failures,
`ProviderRejectedError` for refused requests), so the router treats both kinds of call alike.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.clients.llm.base import (
    LLMProviderError,
    ProviderRejectedError,
    ProviderUnavailableError,
)

__all__ = [
    "LLMProviderError",
    "ProviderRejectedError",
    "ProviderUnavailableError",
    "SpeechSegment",
    "SpeechToText",
    "TranscriptionRequest",
    "TranscriptionResponse",
]


@dataclass(frozen=True, slots=True)
class TranscriptionRequest:
    task: str
    model: str
    audio: bytes
    media_type: str
    # The task's prompt: context and vocabulary hints for providers that accept one.
    prompt: str
    timeout_s: float
    # BCP 47 tags the caller expects (e.g. the party's language); empty = detect.
    language_hints: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SpeechSegment:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True, slots=True)
class TranscriptionResponse:
    model: str
    provider: str
    text: str
    language: str | None
    segments: tuple[SpeechSegment, ...]
    # Audio duration the provider billed, in seconds.
    duration_s: Decimal
    latency_ms: int
    request_id: str | None = None


class SpeechToText(Protocol):
    @property
    def name(self) -> str: ...

    async def transcribe(self, request: TranscriptionRequest) -> TranscriptionResponse: ...

    async def close(self) -> None: ...
