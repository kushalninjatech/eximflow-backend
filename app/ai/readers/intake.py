"""Smart inbox readers (BUILD_PROMPT §8.1, §8.3; ADR 0016, 0049-0051).

All four see untrusted message text and nothing else; none has tools; each returns one typed model.
`ReplyDraftReader` also takes the requesting member's instruction, which is trusted (it comes from
an authenticated person in the tenant, not from message text) and goes into the system prompt.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText, content_ref
from app.ai.router.router import RouterResult, RunContext
from app.ai.schemas.intake import (
    IntakeClassification,
    MessageTranslation,
    ReplyDraft,
    RequirementExtraction,
)
from app.core.tenancy import TenantContext

MAX_INSTRUCTION_CHARS = 1000


class TranslationReader(Reader[MessageTranslation]):
    task: ClassVar[str] = "message_translate"
    output_type = MessageTranslation


class IntakeClassifyReader(Reader[IntakeClassification]):
    task: ClassVar[str] = "intake_classify"
    output_type = IntakeClassification


class RequirementExtractReader(Reader[RequirementExtraction]):
    task: ClassVar[str] = "requirement_extract"
    output_type = RequirementExtraction


def clean_instruction(text: str) -> str:
    """One paragraph, no template braces, capped: the instruction is trusted but still bounded."""
    flat = " ".join(text.replace("{", "(").replace("}", ")").split())
    return flat[:MAX_INSTRUCTION_CHARS]


class ReplyDraftReader(Reader[ReplyDraft]):
    task: ClassVar[str] = "reply_draft"
    output_type = ReplyDraft

    async def draft(
        self,
        ctx: TenantContext,
        data: ReaderInput,
        *,
        instruction: str,
        workflow: str,
        node: str,
        shipment_id: uuid.UUID | None = None,
    ) -> RouterResult[ReplyDraft]:
        refs = {f"item_{i}": content_ref(item) for i, item in enumerate(data.items)}
        return await self._router.run(
            ctx,
            self.task,
            messages=self.build_messages(data),
            output_type=self.output_type,
            meta=RunContext(workflow=workflow, node=node, input_refs=refs, shipment_id=shipment_id),
            prompt_vars={"instruction": clean_instruction(instruction) or "Acknowledge politely."},
        )


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def quote_found(quote: str | None, sources: Iterable[UntrustedText]) -> bool:
    """A quote counts as evidence only if it occurs verbatim (whitespace/case-insensitive) in one
    of the texts the reader saw."""
    if not quote or not quote.strip():
        return False
    needle = _norm(quote)
    return any(needle in _norm(s.text) for s in sources)


def evidence_share(quotes: Iterable[str | None], sources: Iterable[UntrustedText]) -> float:
    """Share of non-empty quotes found verbatim; 0.0 when there are none (hard rule 5)."""
    texts = list(sources)
    wanted = [q for q in quotes if q and q.strip()]
    if not wanted:
        return 0.0
    return sum(1 for q in wanted if quote_found(q, texts)) / len(wanted)
