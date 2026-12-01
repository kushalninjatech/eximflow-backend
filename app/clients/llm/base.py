"""LLM provider port (ADR 0004, 0013). Vendor-free: adapters translate to and from their SDK.

Every adapter offers two calls:

- `complete_structured`: messages + a Pydantic output model + model id + params. The adapter uses
  the provider's native structured-output mode, then validates the text against the model. It
  returns the parsed object (or the validation error), the raw text, normalised usage, latency and
  the provider's request id. Validation failures are *returned*, not raised, so the router can
  record the tokens it paid for and retry with the error.
- `stream_text`: plain text streaming for chat (Purser).

Provider failures are raised as `LLMProviderError` subclasses; the router decides what to do next.
`complete_structured` and `stream_text` carry no tools: a model call made through them can only
return data (CLAUDE.md hard rule 3, BUILD_PROMPT §12).

The one exception is `stream_turn` (ADR 0058): Purser's planner, the only open-ended loop
(BUILD_PROMPT §6.1). It streams text and returns the tool calls the model asked for; *our* code
decides whether and how to run them. Readers never reach it (the router only routes `planner`
tasks there), and adapters that don't implement it raise `ProviderRejectedError`.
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


@dataclass(frozen=True, slots=True)
class ToolCallPart:
    """A tool call the model asked for (assistant side)."""

    id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True, slots=True)
class ToolResultPart:
    """Our answer to one tool call (user side)."""

    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class ProviderBlocksPart:
    """A provider's own assistant content, echoed back unchanged on the next request of the same
    turn (e.g. Anthropic thinking blocks must be passed back as they came). Other providers
    ignore it and use the message's portable parts."""

    provider: str
    blocks: tuple[dict[str, object], ...]


type ContentPart = TextPart | ImagePart | ToolCallPart | ToolResultPart | ProviderBlocksPart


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
        """Readable text: text parts and tool results (what the model reads as words)."""
        out: list[str] = []
        for p in self.parts:
            if isinstance(p, TextPart):
                out.append(p.text)
            elif isinstance(p, ToolResultPart):
                out.append(p.content)
        return "\n".join(out)

    @property
    def tool_calls(self) -> tuple[ToolCallPart, ...]:
        return tuple(p for p in self.parts if isinstance(p, ToolCallPart))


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


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool offered to the planner: name, description and JSON Schema of its input."""

    name: str
    description: str
    input_schema: dict[str, object]


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """End of one planner step: usage, the tool calls asked for, and the assistant message to
    append before the tool results (portable parts + the provider's own blocks)."""

    model: str
    provider: str
    usage: LLMUsage
    latency_ms: int
    tool_calls: tuple[ToolCallPart, ...]
    assistant: LLMMessage
    request_id: str | None = None
    stop_reason: str | None = None


type TurnEvent = TextDelta | TurnEnd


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

    def stream_turn(
        self, request: LLMRequest, tools: Sequence[ToolSpec], *, tools_enabled: bool
    ) -> AsyncIterator[TurnEvent]:
        """One planner step. `tools_enabled=False` keeps the tools declared (stable prompt
        prefix) but tells the model it may not call them now."""
        ...

    async def close(self) -> None: ...


async def unsupported_turn(provider: str, model: str) -> AsyncIterator[TurnEvent]:
    """`stream_turn` for adapters without tool use: rejected, so the router falls back."""
    raise ProviderRejectedError(provider, model, "tool turns are not supported by this adapter")
    yield TextDelta("")  # pragma: no cover - makes this an async generator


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
