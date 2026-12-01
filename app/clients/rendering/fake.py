"""Scripted renderer for tests and local runs without the real one."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Mapping, Sequence

from app.clients.rendering.base import RenderedPage, RenderError, RenderLimits
from app.core.evidence import WordBox

# A valid 1x1 white PNG.
BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
)
BROKEN_MARKER = b"FAKE-UNRENDERABLE"


class FakeRenderer:
    def __init__(
        self, pages: int = 1, words: Mapping[int, Sequence[WordBox]] | None = None
    ) -> None:
        self.pages = pages
        self.words = dict(words or {})
        self.calls = 0

    async def render_pages(
        self, data: bytes, mime_type: str, limits: RenderLimits
    ) -> AsyncIterator[RenderedPage]:
        self.calls += 1
        if BROKEN_MARKER in data:
            raise RenderError(
                "We couldn't read this file. It may be damaged; try exporting it again."
            )
        if self.pages > limits.max_pages:
            raise RenderError(f"This file has {self.pages} pages; the limit is {limits.max_pages}.")
        for number in range(1, self.pages + 1):
            yield RenderedPage(number, BLANK_PNG, 1, 1, tuple(self.words.get(number, ())))
