"""Support requests data access: tenant-scoped through RLS."""

from __future__ import annotations

from app.models.support_request import SupportRequest
from app.repositories.base import BaseRepository


class SupportRequestRepository(BaseRepository[SupportRequest]):
    model = SupportRequest
