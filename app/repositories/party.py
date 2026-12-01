"""Party, address and contact data access (tenant-scoped)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select

from app.models.party import Contact, Party, PartyAddress
from app.repositories.base import BaseRepository


class PartyRepository(BaseRepository[Party]):
    model = Party

    async def get_live(self, party_id: uuid.UUID, *, lock: bool = False) -> Party | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        role: str | None,
        country: str | None,
        q: str | None,
        include_inactive: bool,
        cursor: str | None,
        limit: int | None,
        include_archived: bool = False,
    ) -> tuple[list[Party], str | None]:
        stmt = select(Party)
        if not include_archived:
            stmt = stmt.where(Party.archived_at.is_(None))
        if role:
            stmt = stmt.where(Party.roles.contains([role]))
        if country:
            stmt = stmt.where(Party.country == country)
        if not include_inactive:
            stmt = stmt.where(Party.is_active.is_(True))
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Party.legal_name.ilike(pattern),
                    Party.display_name.ilike(pattern),
                    func.similarity(Party.legal_name, q) > 0.3,
                )
            )
        return await self.page(stmt, sort=[Party.legal_name, Party.id], cursor=cursor, limit=limit)

    async def find_by_email_domain(self, domain: str) -> list[Party]:
        stmt = select(Party).where(
            Party.archived_at.is_(None), Party.email_domains.contains([domain.lower()])
        )
        return list((await self.db.execute(stmt)).scalars())


class PartyAddressRepository(BaseRepository[PartyAddress]):
    model = PartyAddress

    async def for_party(self, party_id: uuid.UUID) -> list[PartyAddress]:
        stmt = (
            select(PartyAddress)
            .where(PartyAddress.party_id == party_id, PartyAddress.archived_at.is_(None))
            .order_by(PartyAddress.is_default.desc(), PartyAddress.kind, PartyAddress.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_party(
        self, party_id: uuid.UUID, address_id: uuid.UUID
    ) -> PartyAddress | None:
        stmt = select(PartyAddress).where(
            PartyAddress.id == address_id,
            PartyAddress.party_id == party_id,
            PartyAddress.archived_at.is_(None),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def clear_default(self, party_id: uuid.UUID, kind: str) -> None:
        for address in await self.for_party(party_id):
            if address.kind == kind and address.is_default:
                address.is_default = False
        await self.db.flush()


class ContactRepository(BaseRepository[Contact]):
    model = Contact

    async def for_party(self, party_id: uuid.UUID) -> list[Contact]:
        stmt = (
            select(Contact)
            .where(Contact.party_id == party_id, Contact.archived_at.is_(None))
            .order_by(Contact.is_primary.desc(), Contact.name, Contact.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_party(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> Contact | None:
        stmt = select(Contact).where(
            Contact.id == contact_id, Contact.party_id == party_id, Contact.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_archived(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> Contact | None:
        stmt = select(Contact).where(
            Contact.id == contact_id, Contact.party_id == party_id, Contact.archived_at.is_not(None)
        )
        return (await self.db.execute(stmt.with_for_update())).scalar_one_or_none()

    async def clear_primary(self, party_id: uuid.UUID) -> None:
        for contact in await self.for_party(party_id):
            contact.is_primary = False
        await self.db.flush()
