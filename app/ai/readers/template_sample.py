"""Reader: a designer template drafted from a sample document (#662, ADR 0712).

The sample is a third party's document: untrusted. A PDF or image arrives as its rendered page
images (one nonce-delimited image block per page, in order, at most 10); a Word or Excel file as
text blocks (`app/services/template_sample_sources.py`). The document type and the block kinds
with their allowed keys are trusted: the type goes in the trusted context, the kinds and keys
fill the system prompt from #333's allow-list (`layout_renderer.BLOCKS`), never from the sample.

The output is `TemplateDraft` (`template_draft.v1`). Its keys are plain strings on purpose: the
deterministic checks (`app/services/template_sample_checks.py`) drop any key #333 doesn't allow
for its block and list it as unmapped, so no instruction in the sample can add a field.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedImage, UntrustedText
from app.ai.router.router import RouterResult
from app.ai.schemas.template_draft import TemplateDraft
from app.core.tenancy import TenantContext
from app.services.compose.layout_renderer import BLOCKS
from app.services.template_sample_sources import SampleBlock

TASK = "template_from_sample"
WORKFLOW = "template_samples"
MAX_PAGES = 10


def block_kinds_text() -> str:
    """The trusted list of block kinds and the keys each may print, for the system prompt."""
    lines: list[str] = []
    for spec in BLOCKS.values():
        keys = ", ".join(f"`{i.key}`" for i in spec.items) or "(no items)"
        options = f"; options: {', '.join(spec.options)}" if spec.options else ""
        lines.append(f"- `{spec.kind.value}`: {keys}{options}")
    return "\n".join(lines)


def _context(document_type: str, source_mode: str) -> dict[str, str]:
    return {"document_type": document_type, "source_mode": source_mode}


def vision_input(
    document_id: str, pages: Sequence[tuple[int, bytes]], *, document_type: str
) -> ReaderInput:
    """One untrusted image block per page PNG, in page order, at most `MAX_PAGES`."""
    ordered = sorted(pages, key=lambda p: p[0])[:MAX_PAGES]
    items = [
        UntrustedImage(png, "image/png", source=f"doc:{document_id}", ref=f"doc:{document_id}#p{n}")
        for n, png in ordered
    ]
    return ReaderInput(items=items, context=_context(document_type, "vision"))


def text_input(
    document_id: str, blocks: Sequence[SampleBlock], *, document_type: str
) -> ReaderInput:
    """One untrusted text block per paragraph run, table or sheet, in document order."""
    items = [
        UntrustedText(
            text=f"[{b.ref}]\n{b.text}",
            source=f"doc:{document_id}",
            ref=f"doc:{document_id}#{b.ref}",
        )
        for b in blocks
    ]
    return ReaderInput(items=items, context=_context(document_type, "text"))


class TemplateSampleReader(Reader[TemplateDraft]):
    task: ClassVar[str] = TASK
    output_type = TemplateDraft
    instruction: ClassVar[str] = (
        "Read the sample above (page images in order, or text blocks) and return the JSON object."
    )

    async def draft(
        self, ctx: TenantContext, data: ReaderInput, *, node: str
    ) -> RouterResult[TemplateDraft]:
        return await self.read(
            ctx,
            data,
            workflow=WORKFLOW,
            node=node,
            prompt_vars={"block_kinds": block_kinds_text()},
        )
