"""AI suggestions (`ai_suggestions`, #179). RLS scopes every query to the caller's workspace."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select, update

from app.models.ai_suggestion import AISuggestion, AISuggestionStatus
from app.repositories.base import BaseRepository


class AISuggestionRepository(BaseRepository[AISuggestion]):
    model = AISuggestion

    async def search(
        self,
        *,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
        status: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[AISuggestion], str | None]:
        """Newest first."""
        stmt = select(AISuggestion)
        if subject_type is not None:
            stmt = stmt.where(AISuggestion.subject_type == subject_type)
        if subject_id is not None:
            stmt = stmt.where(AISuggestion.subject_id == subject_id)
        if status is not None:
            stmt = stmt.where(AISuggestion.status == status)
        return await self.page(
            stmt,
            sort=[AISuggestion.created_at, AISuggestion.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def supersede_open(
        self, *, subject_type: str, subject_id: uuid.UUID, field: str | None
    ) -> builtins.list[uuid.UUID]:
        """Mark the open suggestions for the same record and field superseded; their ids."""
        field_match = AISuggestion.field.is_(None) if field is None else AISuggestion.field == field
        stmt = (
            update(AISuggestion)
            .where(
                AISuggestion.subject_type == subject_type,
                AISuggestion.subject_id == subject_id,
                field_match,
                AISuggestion.status == AISuggestionStatus.OPEN.value,
            )
            .values(status=AISuggestionStatus.SUPERSEDED.value)
            .returning(AISuggestion.id)
        )
        return list((await self.db.execute(stmt)).scalars())
