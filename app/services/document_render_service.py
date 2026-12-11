"""Renders a document's pages once (ADR 0029). Runs in the `ingest` worker.

1. A short transaction claims the document. If another document with the same bytes is already
   rendered, its page rows are copied (same images, same word boxes) and nothing is rasterised.
2. Outside any transaction the file is read from storage and rendered page by page; each PNG is
   stored under a key derived from the file's hash, so the same file is never rendered twice.
3. A second short transaction writes the pages and marks the document ready (or failed, with a
   message safe to show).

No database transaction is held while a page renders.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.clients.rendering.base import DocumentRenderer, RenderedPage, RenderError, RenderLimits
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import ActorType
from app.core.document_constants import RenderStatus
from app.core.evidence import WordBox
from app.core.files import STORED_ONLY_MIME_TYPES
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.document import Document, DocumentPage
from app.repositories.document import DocumentRepositories, DocumentScope

log = get_logger("documents.render")

SUBJECT = "document"


class RenderOutcome(StrEnum):
    RENDERED = "rendered"
    COPIED = "copied"  # reused the pages of an identical file
    ALREADY_DONE = "already_done"
    NOT_FOUND = "not_found"  # the upload never committed
    FAILED = "failed"
    SKIPPED = "skipped"  # a stored-only type: never rendered


@dataclass(frozen=True, slots=True)
class _Job:
    storage_key: str
    mime_type: str
    sha256: str


@dataclass(frozen=True, slots=True)
class _StoredPage:
    number: int
    key: str
    width: int
    height: int
    words: list[dict[str, Any]]


def words_to_json(words: tuple[WordBox, ...]) -> list[dict[str, Any]]:
    return [
        {
            "t": w.text,
            "x0": round(w.x0, 6),
            "y0": round(w.y0, 6),
            "x1": round(w.x1, 6),
            "y1": round(w.y1, 6),
            "l": w.line,
        }
        for w in words
    ]


def words_from_json(raw: list[dict[str, Any]]) -> list[WordBox]:
    return [
        WordBox(
            str(w["t"]), float(w["x0"]), float(w["y0"]), float(w["x1"]), float(w["y1"]), int(w["l"])
        )
        for w in raw
    ]


def page_key(sha256: str, dpi: int, number: int) -> str:
    return f"documents/pages/{sha256}/{dpi}dpi/{number}.png"


class DocumentRenderService:
    def __init__(
        self,
        scope: DocumentScope,
        storage: ObjectStorage,
        renderer: DocumentRenderer,
        limits: RenderLimits,
        *,
        wait_s: float = 10.0,
        poll_s: float = 0.5,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._scope = scope
        self._storage = storage
        self._renderer = renderer
        self._limits = limits
        self._wait_s = wait_s
        self._poll_s = poll_s
        self._sleep = sleep

    async def render(self, ctx: TenantContext, document_id: uuid.UUID) -> RenderOutcome:
        ctx = ctx.model_copy(update={"actor_type": ActorType.SYSTEM, "actor_id": None})
        claimed = await self._claim(ctx, document_id)
        if isinstance(claimed, RenderOutcome):
            return claimed
        try:
            pages = await self._render(ctx, claimed)
        except RenderError as exc:
            await self._fail(ctx, document_id, str(exc))
            return RenderOutcome.FAILED
        except Exception:
            await self._fail(ctx, document_id, copy.DOCUMENTS["render_failed"])
            raise
        await self._finish(ctx, document_id, pages)
        return RenderOutcome.RENDERED

    # ---------------------------------------------------------------- steps

    async def _claim(self, ctx: TenantContext, document_id: uuid.UUID) -> _Job | RenderOutcome:
        waited = 0.0
        while True:
            async with self._scope(ctx) as r:
                doc = await r.documents.get_doc(document_id, lock=True)
                if doc is not None:
                    return await self._claim_found(ctx, r, doc)
            if waited >= self._wait_s:
                log.info("render_document_missing", document_id=str(document_id))
                return RenderOutcome.NOT_FOUND
            await self._sleep(self._poll_s)
            waited += self._poll_s

    async def _claim_found(
        self, ctx: TenantContext, r: DocumentRepositories, doc: Document
    ) -> _Job | RenderOutcome:
        if doc.render_status == RenderStatus.READY:
            return RenderOutcome.ALREADY_DONE
        if doc.mime_type in STORED_ONLY_MIME_TYPES:
            return RenderOutcome.SKIPPED  # stored as uploaded: a stale task keeps `no_preview`
        donor = await r.documents.rendered_with_sha(doc.sha256, exclude=doc.id)
        if donor is not None:
            donor_pages = await r.pages.for_document(donor.id)
            await r.pages.replace(
                doc.id,
                [
                    DocumentPage(
                        tenant_id=doc.tenant_id,
                        document_id=doc.id,
                        page_number=p.page_number,
                        image_key=p.image_key,
                        width_px=p.width_px,
                        height_px=p.height_px,
                        has_text_layer=p.has_text_layer,
                        words=p.words,
                    )
                    for p in donor_pages
                ],
            )
            self._mark_ready(doc, len(donor_pages), any(p.has_text_layer for p in donor_pages))
            await r.documents.flush()
            await self._rendered_event(ctx, r, doc, copied=True)
            return RenderOutcome.COPIED
        doc.render_status = RenderStatus.RENDERING.value
        doc.render_error = None
        await r.documents.flush()
        return _Job(doc.storage_key, doc.mime_type, doc.sha256)

    async def _render(self, ctx: TenantContext, job: _Job) -> list[_StoredPage]:
        data = await self._storage.get(ctx, job.storage_key)
        stored: list[_StoredPage] = []
        async for page in self._renderer.render_pages(data, job.mime_type, self._limits):
            stored.append(await self._store_page(ctx, job, page))
        if not stored:
            raise RenderError(copy.DOCUMENTS["render_failed"])
        return stored

    async def _store_page(self, ctx: TenantContext, job: _Job, page: RenderedPage) -> _StoredPage:
        key = page_key(job.sha256, self._limits.dpi, page.number)
        await self._storage.put(ctx, key, page.png, "image/png")
        return _StoredPage(page.number, key, page.width, page.height, words_to_json(page.words))

    async def _finish(
        self, ctx: TenantContext, document_id: uuid.UUID, pages: list[_StoredPage]
    ) -> None:
        async with self._scope(ctx) as r:
            doc = await r.documents.get_doc(document_id, lock=True)
            if doc is None:  # pragma: no cover - deleted while rendering
                return
            await r.pages.replace(
                doc.id,
                [
                    DocumentPage(
                        tenant_id=doc.tenant_id,
                        document_id=doc.id,
                        page_number=p.number,
                        image_key=p.key,
                        width_px=p.width,
                        height_px=p.height,
                        has_text_layer=bool(p.words),
                        words=p.words,
                    )
                    for p in pages
                ],
            )
            self._mark_ready(doc, len(pages), any(p.words for p in pages))
            await r.documents.flush()
            await self._rendered_event(ctx, r, doc, copied=False)

    async def _fail(self, ctx: TenantContext, document_id: uuid.UUID, message: str) -> None:
        async with self._scope(ctx) as r:
            doc = await r.documents.get_doc(document_id, lock=True)
            if doc is None:  # pragma: no cover - deleted while rendering
                return
            doc.render_status = RenderStatus.FAILED.value
            doc.render_error = message[:500]
            await r.documents.flush()
            await r.events.append(
                ctx,
                type="document.render_failed",
                subject_type=SUBJECT,
                subject_id=doc.id,
                payload={"reason": doc.render_error},
            )

    @staticmethod
    def _mark_ready(doc: Document, page_count: int, has_text: bool) -> None:
        doc.render_status = RenderStatus.READY.value
        doc.render_error = None
        doc.page_count = page_count
        doc.has_text_layer = has_text
        doc.rendered_at = clock.now()

    @staticmethod
    async def _rendered_event(
        ctx: TenantContext, r: DocumentRepositories, doc: Document, *, copied: bool
    ) -> None:
        await r.events.append(
            ctx,
            type="document.rendered",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={
                "page_count": doc.page_count,
                "has_text_layer": doc.has_text_layer,
                "reused_pages": copied,
            },
        )
