"""Document drafting and follow-ups on the real test database.

Storage, queue, scanner are fakes; the PDF renderer is the HTML-only fake (Pango isn't assumed on
CI machines), so generated files are HTML and the agreement check reads them directly.
"""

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
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def pdf() -> HtmlOnlyRenderer:
    return HtmlOnlyRenderer()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage, queue: FakeTaskQueue, pdf: HtmlOnlyRenderer) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: pdf
    return app
