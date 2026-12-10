"""#714 platform holds (ADR 0704)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends

from app.api.deps.base import get_session_factory
from app.db.session import SessionMaker
from app.services.workspace_hold_service import WorkspaceHoldService


def get_workspace_hold_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> WorkspaceHoldService:
    return WorkspaceHoldService(sessions)
