"""Claim evidence as a Word file (#812): stored as a document with no page preview."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import copy
from tests import stored_types_support as s
from tests.integration.claims.support import create
from tests.integration.claims.test_claim_evidence_api import (
    DOCUMENTS,
    attach,
    evidence_rows,
    frozen,  # noqa: F401  (autouse: the clock the claims tests run on)
)
from tests.integration.conftest import Workspace
from tests.integration.payments.support import ok


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


async def test_word_evidence_is_stored_without_preview(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    claim = await create(client, ws)
    r = await attach(
        client,
        claim,
        ws.headers(),
        data=s.DOCX,
        filename="survey.docx",
        content_type="application/octet-stream",
    )
    made = ok(r, 201)
    assert made["file_name"] == "survey.docx"
    assert len(await evidence_rows(ws, claim["id"])) == 1
    doc = ok(await client.get(f"{DOCUMENTS}/{made['document_id']}", headers=ws.headers()))
    assert doc["mime_type"] == s.DOCX_MIME
    assert doc["render_status"] == "failed"
    assert doc["render_error"] == copy.DOCUMENTS["no_preview"]
    assert queue.enqueued == []
