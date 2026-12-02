"""Fixtures for the report tests on the real database: fake storage and task queue (export jobs
run in the test), a PDF renderer (WeasyPrint when Pango is installed, else the HTML stand-in)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue
from app.clients.pdf.base import PdfRenderer
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.fake import FakeStorage


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def pdf() -> PdfRenderer:
    return WeasyPrintRenderer() if weasyprint_available() else HtmlOnlyRenderer()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app
