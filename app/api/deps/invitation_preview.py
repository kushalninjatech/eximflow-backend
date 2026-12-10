"""#61 invitation preview (ACC-03)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends

from app.api.deps.base import get_session_factory
from app.db.session import SessionMaker
from app.services.invitation_preview_service import InvitationPreviewService


def get_invitation_preview_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> InvitationPreviewService:
    """The public preview: it opens its own system and tenant sessions (webhook pattern)."""
    return InvitationPreviewService(sessions)
