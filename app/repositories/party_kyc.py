"""KYC files of parties (ADR 0131). Tenant-scoped by RLS."""

from __future__ import annotations

import builtins
import uuid
from datetime import date

from sqlalchemy import or_, select

from app.models.document import Document
from app.models.party import Party
from app.models.party_kyc import PartyKycDocument
from app.repositories.base import BaseRepository


class PartyKycRepository(BaseRepository[PartyKycDocument]):
    model = PartyKycDocument

    async def for_party(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[PartyKycDocument]:
        stmt = select(PartyKycDocument).where(PartyKycDocument.party_id == party_id)
        if not include_archived:
            stmt = stmt.where(PartyKycDocument.archived_at.is_(None))
        stmt = stmt.order_by(PartyKycDocument.expires_on.asc().nulls_last(), PartyKycDocument.id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_party(
        self, party_id: uuid.UUID, document_id: uuid.UUID, *, lock: bool = False
    ) -> PartyKycDocument | None:
        stmt = select(PartyKycDocument).where(
            PartyKycDocument.id == document_id, PartyKycDocument.party_id == party_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_live(self, document_id: uuid.UUID) -> PartyKycDocument | None:
        stmt = select(PartyKycDocument).where(
            PartyKycDocument.id == document_id, PartyKycDocument.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def expiring(
        self,
        *,
        before: date | None,
        party_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
        valid_after: date | None = None,
    ) -> tuple[builtins.list[PartyKycDocument], str | None]:
        """Live files of live parties, soonest expiry first; `before`: expiring on or before;
        `valid_after`: no expiry or expiring after that day."""
        stmt = (
            select(PartyKycDocument)
            .join(Party, Party.id == PartyKycDocument.party_id)
            .where(PartyKycDocument.archived_at.is_(None), Party.archived_at.is_(None))
        )
        if before is not None:
            stmt = stmt.where(PartyKycDocument.expires_on <= before)
        if valid_after is not None:
            stmt = stmt.where(
                or_(
                    PartyKycDocument.expires_on.is_(None),
                    PartyKycDocument.expires_on > valid_after,
                )
            )
        if party_id is not None:
            stmt = stmt.where(PartyKycDocument.party_id == party_id)
        return await self.page(
            stmt,
            sort=[PartyKycDocument.expires_on, PartyKycDocument.id],
            cursor=cursor,
            limit=limit,
        )

    async def document_exists(self, document_id: uuid.UUID) -> bool:
        stmt = select(Document.id).where(Document.id == document_id)
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def party_names(self, ids: builtins.list[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Party.id, Party.legal_name).where(Party.id.in_(ids))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}
