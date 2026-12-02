"""Scripted speech-to-text for tests and credential-free local runs.

Replies are queued per task (or per `task@model`, which wins): a `FakeTranscript` or an
`LLMProviderError` to raise. Every call is recorded in `calls`. Without a script the fake answers
with a fixed sentence whose billed duration is the audio size at 16 kB per second, so local runs
work without setup.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from decimal import Decimal

from app.clients.speech.base import (
    LLMProviderError,
    SpeechSegment,
    TranscriptionRequest,
    TranscriptionResponse,
)

DEFAULT_TEXT = "Synthetic voice note for local runs."
BYTES_PER_SECOND = 16_000


@dataclass(frozen=True)
class FakeTranscript:
    text: str
    duration_s: Decimal
    language: str | None = "en"
    segments: tuple[SpeechSegment, ...] = ()
    latency_ms: int = 5


type SpeechScriptItem = FakeTranscript | LLMProviderError


@dataclass
class FakeSpeechToText:
    provider_name: str = "fake"
    script: dict[str, deque[SpeechScriptItem]] = field(default_factory=lambda: defaultdict(deque))
    calls: list[TranscriptionRequest] = field(default_factory=list)
    closed: bool = False

    @property
    def name(self) -> str:
        return self.provider_name

    def push(self, key: str, *items: SpeechScriptItem) -> FakeSpeechToText:
        """Queue replies for a task (`"voice_transcribe"`) or one model (`"task@model"`)."""
        self.script[key].extend(items)
        return self

    async def transcribe(self, request: TranscriptionRequest) -> TranscriptionResponse:
        self.calls.append(request)
        item = self._next(request)
        if isinstance(item, LLMProviderError):
            raise item
        segments = item.segments or (SpeechSegment(0, int(item.duration_s * 1000), item.text),)
        return TranscriptionResponse(
            model=request.model,
            provider=self.name,
            text=item.text,
            language=item.language,
            segments=segments,
            duration_s=item.duration_s,
            latency_ms=item.latency_ms,
            request_id=f"fake-stt-{len(self.calls)}",
        )

    def _next(self, request: TranscriptionRequest) -> SpeechScriptItem:
        for key in (f"{request.task}@{request.model}", request.task):
            queue = self.script.get(key)
            if queue:
                return queue.popleft()
        seconds = Decimal(max(1, len(request.audio) // BYTES_PER_SECOND))
        return FakeTranscript(DEFAULT_TEXT, seconds)

    async def close(self) -> None:
        self.closed = True
