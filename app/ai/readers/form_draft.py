"""Reader: "Draft with AI" from a source text (ADR 0456 "Draft with AI"; #94).

The source (an e-mail, a document's page words, pasted text, an enquiry's notes) is untrusted: one
data block per source, whose `source` attribute is the `source_ref` the model must copy into its
evidence. The output type is `FormDraft` narrowed per call to the kind's read paths and the
offered source refs, so the model cannot name any other field or source. The form kind is trusted
context; the person's typed instruction is trusted too, so it goes as its own text part after the
data blocks (context values are limited to short safe tokens) and never into the system prompt.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from app.ai.drafts.checks import SourceBlock
from app.ai.readers.base import Reader, ReaderInput, UntrustedText, content_ref, defang
from app.ai.router.router import RouterResult, RunContext
from app.ai.router.selector import narrow_choices
from app.ai.schemas.form_draft import FormDraft
from app.clients.llm.base import LLMMessage, TextPart
from app.core.tenancy import TenantContext

INSTRUCTION_HEADER = "Trusted instruction from the person filling in the form (not source data):"


def draft_input(kind: str, blocks: Sequence[SourceBlock]) -> ReaderInput:
    """One untrusted block per source (a document page per block, headed with its number)."""
    items = [
        UntrustedText(
            text=f"[page {b.page}]\n{b.text}" if b.page is not None else b.text,
            source=b.ref,
            ref=f"{b.ref}#p{b.page}" if b.page is not None else b.ref,
        )
        for b in blocks
    ]
    return ReaderInput(items=items, context={"kind": kind})


def output_type_for(read_paths: Sequence[str], source_refs: Sequence[str]) -> type[FormDraft]:
    refs = list(dict.fromkeys(source_refs))
    return narrow_choices(
        FormDraft,
        {
            "fields.path": list(read_paths),
            "missing": list(read_paths),
            "fields.evidence.source_ref": refs,
        },
    )


class FormDraftReader(Reader[FormDraft]):
    task: ClassVar[str] = "form_draft_text"
    output_type = FormDraft

    def build_messages(
        self, data: ReaderInput, nonce: str | None = None, *, instruction: str | None = None
    ) -> list[LLMMessage]:
        messages = super().build_messages(data, nonce)
        if not instruction:
            return messages
        parts = list(messages[0].parts)
        # Before the closing instruction, after every data block.
        parts.insert(len(parts) - 1, TextPart(f"{INSTRUCTION_HEADER}\n{defang(instruction)}"))
        return [LLMMessage(messages[0].role, tuple(parts))]

    async def draft(
        self,
        ctx: TenantContext,
        data: ReaderInput,
        *,
        output_type: type[FormDraft],
        instruction: str | None,
        workflow: str,
        node: str,
    ) -> RouterResult[FormDraft]:
        return await self._router.run(
            ctx,
            self.task,
            messages=self.build_messages(data, instruction=instruction),
            output_type=output_type,
            meta=RunContext(
                workflow=workflow,
                node=node,
                input_refs={f"item_{i}": content_ref(item) for i, item in enumerate(data.items)},
            ),
        )
