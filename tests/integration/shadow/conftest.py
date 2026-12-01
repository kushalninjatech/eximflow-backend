"""Shadow mode tests reuse the document-reading fixtures: a fake queue and storage wired into the
API, and scripted model providers answering from synthetic ground truth."""

from __future__ import annotations

from tests.integration.extraction.conftest import app, queue, scripted, storage

__all__ = ["app", "queue", "scripted", "storage"]
