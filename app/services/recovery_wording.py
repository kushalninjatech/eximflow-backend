"""Wording for recovery-option messages: a reader-path model call, else templates (ADR 0057).

The options, recipients and facts are decided in code; this only writes the text a person will
review in Approvals. Facts are passed as a data block (they include names typed into master data,
so they are treated as data, never as instructions). If the model's answer is unusable or a slot
is missing, that slot falls back to the deterministic template.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.recovery_wording import RecoveryWordingReader
from app.core import copy
from app.core.tenancy import TenantContext
from app.core.tracking_constants import MessageRecipientRole, RecoveryOptionKey

WORKFLOW = "exception_planner"


@dataclass(frozen=True)
class Slot:
    option: RecoveryOptionKey
    recipient: MessageRecipientRole
    topic: str
    name: str
    # Template variables for the fallback wording.
    values: Mapping[str, str] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.option.value, self.recipient.value, self.topic)


@dataclass(frozen=True)
class WordingRequest:
    shipment_id: uuid.UUID
    facts: Mapping[str, str]
    slots: Sequence[Slot]


@dataclass(frozen=True)
class WordingResult:
    texts: dict[tuple[str, str, str], tuple[str, str]]
    source: str  # "ai" | "template"
    ai_run_id: uuid.UUID | None = None


class RecoveryWriter(Protocol):
    async def write(self, ctx: TenantContext, request: WordingRequest) -> WordingResult: ...


class _Safe(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "-"


def template_text(slot: Slot) -> tuple[str, str]:
    m = copy.RECOVERY_MESSAGES
    values = _Safe({"name": slot.name, **slot.values})
    if slot.recipient is MessageRecipientRole.CUSTOMER:
        return m["buyer_subject"].format_map(values), m["buyer"].format_map(values)
    topic = m.get(f"topic_{slot.option.value}", slot.option.value)
    subject = m["carrier_subject"].format_map(_Safe({**values, "topic": topic}))
    body = m.get(slot.topic, m["buyer"]).format_map(values)
    return subject, body


class TemplateRecoveryWriter:
    async def write(self, ctx: TenantContext, request: WordingRequest) -> WordingResult:
        return WordingResult({s.key: template_text(s) for s in request.slots}, "template")


def facts_block(request: WordingRequest) -> str:
    lines = [f"{k}: {v}" for k, v in sorted(request.facts.items())]
    for slot in request.slots:
        lines.append(
            f"slot: {slot.option.value} / {slot.recipient.value} / {slot.topic} -> {slot.name}"
        )
    return "\n".join(lines)


class ReaderRecoveryWriter:
    def __init__(self, reader: RecoveryWordingReader) -> None:
        self._reader = reader
        self._fallback = TemplateRecoveryWriter()

    async def write(self, ctx: TenantContext, request: WordingRequest) -> WordingResult:
        if not request.slots:
            return WordingResult({}, "template")
        result = await self._reader.read(
            ctx,
            ReaderInput(
                items=[UntrustedText(text=facts_block(request), source="our_records")],
                context={"slots": str(len(request.slots))},
            ),
            workflow=WORKFLOW,
            node="wording",
            shipment_id=request.shipment_id,
        )
        templates = await self._fallback.write(ctx, request)
        if not result.ok or result.output is None:
            return templates
        wanted = {s.key for s in request.slots}
        texts = dict(templates.texts)
        used = 0
        for m in result.output.messages:
            key = (m.option.value, m.recipient.value, m.topic)
            if key in wanted:
                texts[key] = (m.subject.strip(), m.body.strip())
                used += 1
        if used == 0:
            return templates
        return WordingResult(texts, "ai", result.run.id)
