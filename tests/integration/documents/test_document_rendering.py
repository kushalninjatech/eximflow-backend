"""Rendering runs once per file, outside any transaction, and survives retries."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.clients.rendering.base import RenderedPage, RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.storage.fake import FakeStorage
from app.db.session import tenant_session
from app.repositories.document import DocumentRepositories, document_scope
from app.services.document_render_service import DocumentRenderService, RenderOutcome
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import URL, ctx_for, render, uploaded
from tests.integration.links_support import new_shipment
from tests.synthetic_documents import BL_LINES, image, pdf, scanned_pdf


class CountingRenderer:
    def __init__(self) -> None:
        self.calls = 0
        self._inner = PdfiumRenderer()

    async def render_pages(
        self, data: bytes, mime_type: str, limits: RenderLimits
    ) -> AsyncIterator[RenderedPage]:
        self.calls += 1
        async for page in self._inner.render_pages(data, mime_type, limits):
            yield page


class ExplodingRenderer:
    async def render_pages(
        self, data: bytes, mime_type: str, limits: RenderLimits
    ) -> AsyncIterator[RenderedPage]:
        raise RuntimeError("renderer crashed")
        yield  # pragma: no cover


async def pages_of(ws: Workspace, doc_id: str) -> list[Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return await DocumentRepositories.for_session(s).pages.for_document(uuid.UUID(doc_id))


async def test_render_stores_pages_and_word_boxes(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    body = await uploaded(
        client, ws, pdf([BL_LINES, ["Page two text"]]), document_type_code="BL_DRAFT"
    )
    assert await render(ws, storage, body["id"]) is RenderOutcome.RENDERED
    pages = await pages_of(ws, body["id"])
    assert [p.page_number for p in pages] == [1, 2]
    first = pages[0]
    assert first.has_text_layer
    word = first.words[0]
    assert (word["t"], word["l"]) == ("BILL", 0)
    assert word["x0"] == pytest.approx(72 / 595.28, abs=0.01)
    assert [w["t"] for w in pages[1].words] == ["Page", "two", "text"]
    assert first.image_key == f"documents/pages/{body['sha256']}/72dpi/1.png"
    assert storage.objects[f"tenants/{ws.tenant_id}/{first.image_key}"][0].startswith(b"\x89PNG")
    feed = (
        await client.get(
            "/api/v1/activity", params={"subject_id": body["id"]}, headers=ws.headers()
        )
    ).json()["items"]
    rendered = next(e for e in feed if e["type"] == "document.rendered")
    assert rendered["actor_type"] == "system"
    assert rendered["payload"] == {"page_count": 2, "has_text_layer": True, "reused_pages": False}


async def test_scans_and_images_have_no_text_layer(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    for data in (scanned_pdf(), image("JPEG"), image("TIFF", frames=2)):
        body = await uploaded(client, ws, data, document_type_code="PHYTO")
        await render(ws, storage, body["id"])
        detail = (await client.get(f"{URL}/{body['id']}", headers=ws.headers())).json()
        assert detail["render_status"] == "ready"
        assert detail["has_text_layer"] is False
        assert all(not p["has_text_layer"] for p in detail["pages"])


async def test_the_same_file_is_rendered_once(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    renderer = CountingRenderer()
    a = await uploaded(
        client, ws, document_type_code="COA", shipment_id=await new_shipment(client, ws)
    )
    b = await uploaded(
        client, ws, document_type_code="COA", shipment_id=await new_shipment(client, ws)
    )
    assert await render(ws, storage, a["id"], renderer) is RenderOutcome.RENDERED
    assert await render(ws, storage, b["id"], renderer) is RenderOutcome.COPIED
    assert await render(ws, storage, b["id"], renderer) is RenderOutcome.ALREADY_DONE
    assert renderer.calls == 1
    pa, pb = await pages_of(ws, a["id"]), await pages_of(ws, b["id"])
    assert [p.image_key for p in pa] == [p.image_key for p in pb]
    assert [p.words for p in pa] == [p.words for p in pb]


async def test_rendering_twice_is_harmless(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    body = await uploaded(client, ws)
    service = DocumentRenderService(
        document_scope(ws.sessions), storage, PdfiumRenderer(), RenderLimits(72, 2000, 5), wait_s=0
    )
    claimed = await service._claim(ctx_for(ws), uuid.UUID(body["id"]))  # a worker died here
    assert not isinstance(claimed, RenderOutcome)
    assert await render(ws, storage, body["id"]) is RenderOutcome.RENDERED  # redelivered task
    assert len(await pages_of(ws, body["id"])) == 1


async def test_missing_document_waits_then_gives_up(ws: Workspace, storage: FakeStorage) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    service = DocumentRenderService(
        document_scope(ws.sessions),
        storage,
        PdfiumRenderer(),
        RenderLimits(),
        wait_s=1.0,
        poll_s=0.25,
        sleep=fake_sleep,
    )
    assert await service.render(ctx_for(ws), uuid.uuid4()) is RenderOutcome.NOT_FOUND
    assert sleeps == [0.25] * 4


async def test_too_many_pages_fails_with_a_message(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    body = await uploaded(client, ws, pdf([["a"], ["b"], ["c"]]))
    outcome = await render(ws, storage, body["id"], limits=RenderLimits(72, 2000, 2))
    assert outcome is RenderOutcome.FAILED
    detail = (await client.get(f"{URL}/{body['id']}", headers=ws.headers())).json()
    assert detail["render_error"] == "This file has 3 pages; the limit is 2."
    assert detail["pages"] == []


async def test_password_protected_pdf_fails_with_a_message(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    body = await uploaded(client, ws, pdf(password="synthetic"))
    assert await render(ws, storage, body["id"]) is RenderOutcome.FAILED
    detail = (await client.get(f"{URL}/{body['id']}", headers=ws.headers())).json()
    assert "password" in detail["render_error"]


async def test_unexpected_crash_marks_failed_and_reraises(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    body = await uploaded(client, ws)
    with pytest.raises(RuntimeError):
        await render(ws, storage, body["id"], ExplodingRenderer())
    detail = (await client.get(f"{URL}/{body['id']}", headers=ws.headers())).json()
    assert detail["render_status"] == "failed"
    assert detail["render_error"] == "We couldn't prepare the pages of this file."
    assert "crashed" not in detail["render_error"]
