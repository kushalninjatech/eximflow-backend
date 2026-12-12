"""Voice notes and their suggestions (#127). Tenant-scoped sessions only (RLS)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.party import Contact, Party
from app.models.user import User
from app.models.voice_note import VoiceNote, VoiceNoteProposal
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class VoiceNoteFilters:
    q: str | None = None
    origin: str | None = None
    status: str | None = None
    include_archived: bool = False


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class VoiceNoteRepository(BaseRepository[VoiceNote]):
    model = VoiceNote

    async def get_note(
        self, note_id: uuid.UUID, *, lock: bool = False, include_archived: bool = True
    ) -> VoiceNote | None:
        stmt = select(VoiceNote).where(VoiceNote.id == note_id)
        if not include_archived:
            stmt = stmt.where(VoiceNote.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: VoiceNoteFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[VoiceNote], str | None]:
        stmt = select(VoiceNote)
        if not filters.include_archived:
            stmt = stmt.where(VoiceNote.archived_at.is_(None))
        if filters.origin is not None:
            stmt = stmt.where(VoiceNote.origin == filters.origin)
        if filters.status is not None:
            stmt = stmt.where(VoiceNote.status == filters.status)
        if filters.q:
            stmt = stmt.where(
                cast(VoiceNote.transcript["text"].astext, String).ilike(
                    _like(filters.q), escape="\\"
                )
            )
        return await self.page(
            stmt,
            sort=[VoiceNote.created_at, VoiceNote.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class VoiceNoteProposalRepository(BaseRepository[VoiceNoteProposal]):
    model = VoiceNoteProposal

    async def for_notes(self, note_ids: Sequence[uuid.UUID]) -> builtins.list[VoiceNoteProposal]:
        if not note_ids:
            return []
        stmt = (
            select(VoiceNoteProposal)
            .where(VoiceNoteProposal.voice_note_id.in_(list(note_ids)))
            .order_by(VoiceNoteProposal.created_at, VoiceNoteProposal.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_on_note(
        self, note_id: uuid.UUID, proposal_id: uuid.UUID, *, lock: bool = False
    ) -> VoiceNoteProposal | None:
        stmt = select(VoiceNoteProposal).where(
            VoiceNoteProposal.id == proposal_id, VoiceNoteProposal.voice_note_id == note_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


@dataclass(frozen=True)
class PartyLabel:
    id: uuid.UUID
    name: str
    country: str


class VoiceLookupRepository:
    """Names for a page of notes in one query per kind (no N+1)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def membership_names(
        self, membership_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
        """membership id -> (user id, full name)."""
        if not membership_ids:
            return {}
        stmt = (
            select(Membership.id, User.id, User.full_name)
            .join(User, User.id == Membership.user_id)
            .where(Membership.id.in_(list(set(membership_ids))))
        )
        return {m: (u, n) for m, u, n in (await self.db.execute(stmt)).all()}

    async def user_names(self, user_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Names of users who are members of this workspace (memberships are RLS-scoped)."""
        if not user_ids:
            return {}
        stmt = (
            select(User.id, User.full_name)
            .join(Membership, Membership.user_id == User.id)
            .where(User.id.in_(list(set(user_ids))))
        )
        return {u: n for u, n in (await self.db.execute(stmt)).all()}

    async def parties(self, party_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PartyLabel]:
        if not party_ids:
            return {}
        stmt = select(Party.id, Party.display_name, Party.legal_name, Party.country).where(
            Party.id.in_(list(set(party_ids)))
        )
        return {
            i: PartyLabel(i, d or legal, c)
            for i, d, legal, c in (await self.db.execute(stmt)).all()
        }

    async def party_whatsapp(self, party_id: uuid.UUID) -> str | None:
        """The party's WhatsApp number from master data (primary contact first)."""
        stmt = (
            select(Contact.whatsapp)
            .where(
                Contact.party_id == party_id,
                Contact.archived_at.is_(None),
                Contact.whatsapp.is_not(None),
            )
            .order_by(Contact.is_primary.desc(), Contact.id)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()
