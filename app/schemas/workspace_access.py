"""`GET /workspace/access` (ADR 0704): whether EximFlow has put the workspace on hold."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.core.platform_ops_constants import PlatformHold


class WorkspaceAccessRead(BaseModel):
    """What a member of a held workspace sees. The operator's reason is internal and never here."""

    hold: PlatformHold | None
    title: str
    message: str
    since: datetime | None
    contact_email: str
