"""Reader: an old trade document read into proposed masters (onboarding import, #687, ADR 0724).

The "Draft with AI" machinery reused: the output is `form_draft.v1` narrowed per call to the
onboarding read paths and the offered page refs (`output_type_for`), so the model cannot name a
bank, price or amount field at all. Each page is its own nonce-delimited untrusted block whose
`ref` (`file:<id>#p<n>`) is the `source_ref` the model copies; the system prompt is versioned and
trusted, and its variables carry only trusted values (the company's names, its home country).
`OnboardingVisionReader` reads a scan's page images (no text layer, no OCR), at most
`MAX_VISION_PAGES`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import ClassVar, Protocol

from app.ai.readers.base import ReaderInput, UntrustedImage, UntrustedText, content_ref
from app.ai.readers.form_draft import MAX_VISION_PAGES, FormDraftReader
from app.ai.router.router import RouterResult, RunContext
from app.ai.schemas.form_draft import FormDraft
from app.core.tenancy import TenantContext


class PageLike(Protocol):
    """A page's text in reading order (`app.services.onboarding.handlers.PageText`)."""

    @property
    def number(self) -> int: ...

    @property
    def text(self) -> str: ...


CONTEXT: dict[str, str] = {"kind": "onboarding"}
WORKFLOW = "onboarding_import"


def page_ref(file_id: str, page: int) -> str:
    return f"file:{file_id}#p{page}"


def text_input(file_id: str, pages: Sequence[PageLike]) -> ReaderInput:
    """One untrusted block per page with text, headed with its number."""
    items = [
        UntrustedText(
            text=f"[page {p.number}]\n{p.text}",
            source=f"file:{file_id}",
            ref=page_ref(file_id, p.number),
        )
        for p in pages
        if p.text.strip()
    ]
    return ReaderInput(items=items, context=dict(CONTEXT))


def vision_input(file_id: str, pngs: Sequence[tuple[int, bytes]]) -> ReaderInput:
    """One untrusted image block per page PNG, in page order, at most `MAX_VISION_PAGES`."""
    ordered = sorted(pngs, key=lambda p: p[0])[:MAX_VISION_PAGES]
    items = [
        UntrustedImage(png, "image/png", source=f"file:{file_id}", ref=page_ref(file_id, n))
        for n, png in ordered
    ]
    return ReaderInput(items=items, context=dict(CONTEXT))


def refs_of(data: ReaderInput) -> list[str]:
    """The `source_ref`s the model may cite: the items' refs, in order."""
    return [item.ref for item in data.items if item.ref is not None]


class OnboardingReader(FormDraftReader):
    task: ClassVar[str] = "onboarding_read"

    async def read_document(
        self,
        ctx: TenantContext,
        data: ReaderInput,
        *,
        output_type: type[FormDraft],
        prompt_vars: Mapping[str, str],
        node: str,
    ) -> RouterResult[FormDraft]:
        """`prompt_vars` (`company_names`, `home_country`) come from the workspace's records,
        never from the file."""
        return await self._router.run(
            ctx,
            self.task,
            messages=self.build_messages(data),
            output_type=output_type,
            meta=RunContext(
                workflow=WORKFLOW,
                node=node,
                input_refs={f"item_{i}": content_ref(item) for i, item in enumerate(data.items)},
            ),
            prompt_vars=prompt_vars,
        )


class OnboardingVisionReader(OnboardingReader):
    """The same reading from a scan's page images (no text layer and no OCR text)."""

    task: ClassVar[str] = "onboarding_read_vision"
    instruction: ClassVar[str] = (
        "Read the page image(s) above (the first is page 1) and return the JSON object."
    )
