"""AI suggestions (`ai_suggestions`, #179). RLS scopes every query to the caller's workspace."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import and_, select, update

from app.models.ai_suggestion import AISuggestion, AISuggestionStatus
from app.models.letter_of_credit import LetterOfCredit
from app.repositories.base import BaseRepository


class AISuggestionRepository(BaseRepository[AISuggestion]):
    model = AISuggestion

    async def search(
        self,
        *,
        subject_types: builtins.list[str],
        subject_id: uuid.UUID | None,
        status: str | None,
        cursor: str | None,
        limit: int | None,
        hidden_lc_role: str | None = None,
    ) -> tuple[builtins.list[AISuggestion], str | None]:
        """Newest first, of the given subject types only. `hidden_lc_role` (#200): leave out the
        suggestions on letters of credit of that role (import LCs for a member without finance
        read, ADR 0397 §6)."""
        stmt = select(AISuggestion).where(AISuggestion.subject_type.in_(subject_types))
        if hidden_lc_role is not None:
            hidden = select(LetterOfCredit.id).where(LetterOfCredit.role == hidden_lc_role)
            stmt = stmt.where(
                ~and_(
                    AISuggestion.subject_type == LC_SUBJECT,
                    AISuggestion.subject_id.in_(hidden),
                )
            )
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

    # --- #200 role-aware LC suggestions (ADR 0397 §6)
    async def lc_role(self, lc_id: uuid.UUID) -> str | None:
        """The role of the letter of credit a suggestion is on (None when there is none)."""
        stmt = select(LetterOfCredit.role).where(LetterOfCredit.id == lc_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()


LC_SUBJECT = "letter_of_credit"
