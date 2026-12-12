"""Shared by the voice notes tests (#127): the real `tasks.yaml` plus a `voice_transcribe` task on
a fake speech model (no speech vendor is configured yet, owner decision 3), synthetic audio, and
scripted transcripts and readings."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, SpeechModelSpec, TaskSpec, get_router_config
from app.ai.router.recording import AIRunRecorder, FeatureGate, InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.speech.base import SpeechSegment
from app.clients.speech.fake import FakeSpeechToText, FakeTranscript
from app.core.ai_features import AIFeature

STT_MODEL = "stt-fake"
SPEECH_PROVIDER = "fake"

# Synthetic recordings: the header the type is sniffed from, then filler.
OGG = b"OggS" + b"\x00" * 4000
M4A = b"\x00\x00\x00\x20ftypM4A " + b"\x00" * 4000
MP3 = b"ID3\x04" + b"\x00" * 4000
WAV = b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 4000
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4000
PDF = b"%PDF-1.7\n" + b"\x00" * 4000

OWNER_NOTE = "Remind Priya to chase the CoA from Sunrise by Thursday."
OWNER_SEGMENTS = (
    SpeechSegment(0, 1200, "Okay, quick one."),
    SpeechSegment(1200, 4800, "Remind Priya to chase the CoA from Sunrise by Thursday."),
)
PARTY_NOTE = (
    "Hello sir, from next shipment please send payment to our new bank account, "
    "the old account is closed."
)


def voice_config(base: RouterConfig | None = None) -> RouterConfig:
    real = base or get_router_config()
    return RouterConfig(
        models=real.models,
        speech_models={
            **real.speech_models,
            STT_MODEL: SpeechModelSpec(provider=SPEECH_PROVIDER, per_minute=Decimal("0.006")),
        },
        tiers=real.tiers,
        tasks={
            **real.tasks,
            "voice_transcribe": TaskSpec(
                feature=AIFeature.VOICE_NOTES,
                mode="transcribe",
                prompt_version="v1",
                output_schema="transcript.v1",
                primary=STT_MODEL,
                timeout_s=60,
                cost_ceiling_usd=Decimal("0.50"),
            ),
        },
    )


@dataclass
class VoiceHarness:
    router: ModelRouter
    llm: FakeLLMProvider
    speech: FakeSpeechToText
    recorder: AIRunRecorder

    def model_calls(self) -> int:
        return len(self.llm.calls)

    def speech_calls(self) -> int:
        return len(self.speech.calls)


def voice_harness(
    recorder: AIRunRecorder | None = None,
    *,
    features: FeatureGate | None = None,
    with_transcribe: bool = True,
) -> VoiceHarness:
    llm = FakeLLMProvider(provider_name="anthropic")
    speech = FakeSpeechToText(provider_name=SPEECH_PROVIDER)
    rec = recorder or InMemoryRecorder()
    gate = features if features is not None else (rec if isinstance(rec, FeatureGate) else None)
    router = ModelRouter(
        voice_config() if with_transcribe else get_router_config(),
        {"anthropic": llm},
        prompts=get_prompt_registry(),
        recorder=rec,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(100), requests_per_minute=10_000
        ),
        features=gate,
        speech={SPEECH_PROVIDER: speech},
    )
    return VoiceHarness(router, llm, speech, rec)


def transcript(
    text: str = OWNER_NOTE,
    segments: Sequence[SpeechSegment] = OWNER_SEGMENTS,
    seconds: str = "4.8",
) -> FakeTranscript:
    return FakeTranscript(
        text=text, duration_s=Decimal(seconds), language="en", segments=tuple(segments)
    )


def fact(
    kind: str,
    text: str,
    quote: str,
    *,
    start_ms: int = 1200,
    end_ms: int = 4800,
    confidence: float = 0.9,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "text": text,
        "due_on": extra.get("due_on"),
        "assignee_name": extra.get("assignee_name"),
        "confidence": confidence,
        "evidence": {"start_ms": start_ms, "end_ms": end_ms, "quote": quote},
    }


@dataclass
class Reading:
    proposals: list[dict[str, Any]] = field(default_factory=list)

    def json(self) -> dict[str, Any]:
        return {"proposals": self.proposals}


QUOTE = "remind Priya to chase the CoA from Sunrise by Thursday"


def every_kind() -> Reading:
    """One suggestion of each kind, all quoting the note."""
    return Reading(
        [
            fact(
                "task",
                "Chase CoA from Sunrise Chemicals",
                QUOTE,
                due_on="2026-12-17",
                assignee_name="Priya",
            ),
            fact("note", "Sunrise owes us the CoA", "chase the CoA from Sunrise"),
            fact("memory", "Sunrise sends the CoA late", "the CoA from Sunrise"),
            fact("reply", "Please send the CoA by Thursday.", "chase the CoA"),
            fact("question", "Which shipments still miss a CoA?", "the CoA"),
        ]
    )
