"""PDFs and images read by AI into raw proposals; #687 replaces this stub (ADR 0724)."""

from __future__ import annotations

from app.services.onboarding.handlers import (
    FileHandler,
    FileJob,
    HandlerDeps,
    HandlerResult,
    not_supported_yet,
)


def build_document_handler(deps: HandlerDeps) -> FileHandler:
    """Stub: every file needs a person (`needs_manual`, `not_supported_yet`)."""
    del deps

    async def handle(job: FileJob) -> HandlerResult:
        del job
        return not_supported_yet()

    return handle
