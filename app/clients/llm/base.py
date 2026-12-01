"""LLM provider port (ADR 0004, 0013). Vendor-free: adapters translate to and from their SDK.

Every adapter offers two calls:

- `complete_structured`: messages + a Pydantic output model + model id + params. The adapter uses
  the provider's native structured-output mode, then validates the text against the model. It
  returns the parsed object (or the validation error), the raw text, normalised usage, latency and
  the provider's request id. Validation failures are *returned*, not raised, so the router can
  record the tokens it paid for and retry with the error.
- `stream_text`: plain text streaming for chat (Purser).

Provider failures are raised as `LLMProviderError` subclasses; the router decides what to do next.
Requests carry no tools: a model call made through this port can only return data (CLAUDE.md
hard rule 3, BUILD_PROMPT §12).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError


class ProviderName(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"
    JEV = "jev"


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    media_type: str
    data: bytes


type ContentPart = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: Literal["user", "assistant"]
    parts: tuple[ContentPart, ...]

    @classmethod
    def user(cls, *parts: ContentPart | str) -> LLMMessage:
        return cls("user", tuple(TextPart(p) if isinstance(p, str) else p for p in parts))

    @classmethod
    def assistant(cls, text: str) -> LLMMessage:
        return cls("assistant", (TextPart(text),))

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.parts if isinstance(p, TextPart))


class LLMUsage(BaseModel):
    """Token usage, normalised across providers.

    `input_tokens` counts *uncached* input only; cache reads and cache writes are separate, so
    cost = sum of tokens * that bucket's price. Adapters do the per-provider arithmetic.
    """

    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: LLMUsage) -> LLMUsage:
        return LLMUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


@dataclass(frozen=True, slots=True)
class LLMRequest:
    task: str
    model: str
    system: str
    messages: tuple[LLMMessage, ...]
    max_tokens: int
    timeout_s: float
    temperature: float | None = None
    # Reasoning effort where the provider supports it ("low" | "medium" | "high" ...).
    effort: str | None = None
    # Name of the output schema, for providers that want one (OpenAI `text.format.name`).
    schema_name: str = "output"


@dataclass(frozen=True, slots=True)
class StructuredResponse[T: BaseModel]:
    model: str
    provider: str
    raw_text: str
    parsed: T | None
    validation_error: str | None
    usage: LLMUsage
    latency_ms: int
    request_id: str | None = None
    stop_reason: str | None = None


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class StreamEnd:
    model: str
    provider: str
    usage: LLMUsage
    latency_ms: int
    request_id: str | None = None
    stop_reason: str | None = None


type StreamEvent = TextDelta | StreamEnd


@dataclass(eq=False)
class LLMProviderError(Exception):
    """A provider call failed. `message` is internal (logs, `llm_calls.error`), never shown."""

    provider: str
    model: str
    message: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    request_id: str | None = None

    def __post_init__(self) -> None:
        super().__init__(f"{self.provider}/{self.model}: {self.message}")


class ProviderUnavailableError(LLMProviderError):
    """Transient: network, timeout, 429, 5xx, overloaded. Counts against provider health."""


class ProviderRejectedError(LLMProviderError):
    """The provider refused the request itself (4xx, unsupported schema, missing key)."""


class ProviderRefusalError(LLMProviderError):
    """The model declined to answer (safety stop)."""


class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]: ...

    def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]: ...

    async def close(self) -> None: ...


def parse_output[T: BaseModel](raw_text: str, output_type: type[T]) -> tuple[T | None, str | None]:
    """Validate model text against the output model. Returns (parsed, error)."""
    try:
        return output_type.model_validate_json(_strip_fences(raw_text)), None
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_input=False)
        return None, json.dumps(errors, default=str)[:4000]


def _strip_fences(text: str) -> str:
    # Native JSON modes return bare JSON; tolerate a ```json fence some models still add.
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def text_of(messages: Sequence[LLMMessage]) -> str:
    return "\n".join(m.text for m in messages)
