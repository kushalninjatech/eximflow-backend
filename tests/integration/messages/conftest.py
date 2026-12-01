"""Messages, templates and the inbox by hand on the real test database (ADRs 0096, 0097).

Storage, queue, scanner and PDF renderer are fakes; nothing is ever sent: the outbox is
dispatched explicitly with the fake sender where a test needs it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: HtmlOnlyRenderer()
    return app
