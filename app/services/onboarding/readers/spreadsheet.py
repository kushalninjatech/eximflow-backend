"""Spreadsheets become a normal import (IMX-02); #684 replaces this stub (ADR 0724)."""

from __future__ import annotations

from app.services.onboarding.handlers import (
    FileHandler,
    FileJob,
    HandlerDeps,
    HandlerResult,
    not_supported_yet,
)


def build_spreadsheet_handler(deps: HandlerDeps) -> FileHandler:
    """Stub: every file needs a person (`needs_manual`, `not_supported_yet`)."""
    del deps

    async def handle(job: FileJob) -> HandlerResult:
        del job
        return not_supported_yet()

    return handle
