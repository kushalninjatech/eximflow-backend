"""`transcript.v1`: what a `transcribe` task returns (speech to text, ADR 0013 amendment).

Built by the router from the speech adapter's response, not decoded from model JSON. The text is
untrusted content like any message: it goes to readers, never straight into actions.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class TranscriptSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str


class Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    # BCP 47 tag the provider detected, when it reports one.
    language: str | None = None
    # Billed audio duration in seconds.
    duration_s: Decimal = Field(ge=0)
    segments: list[TranscriptSegment] = Field(default_factory=list)
