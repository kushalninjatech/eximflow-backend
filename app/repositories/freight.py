"""Freight quotes and their charge lines (tenant-scoped through RLS)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import PartyRole
from app.models.freight import FreightQuote, FreightQuoteLine
from app.models.party import Contact, Party
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.party import ContactRepository, PartyRepository

FREIGHT_ROLES = (PartyRole.FREIGHT_FORWARDER.value, PartyRole.SHIPPING_LINE.value)


@dataclass(frozen=True)
class QuoteFilters:
    shipment_id: uuid.UUID | None = None
    origin: str | None = None
    destination: str | None = None
    equipment: str | None = None
    status: str | None = None
    provider_party_id: uuid.UUID | None = None


class FreightQuoteRepository(BaseRepository[FreightQuote]):
    model = FreightQuote

    async def get_one(self, quote_id: uuid.UUID, *, lock: bool = False) -> FreightQuote | None:
        stmt = select(FreightQuote).where(FreightQuote.id == quote_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: QuoteFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[FreightQuote], str | None]:
        stmt = select(FreightQuote)
        if filters.shipment_id is not None:
            stmt = stmt.where(FreightQuote.shipment_id == filters.shipment_id)
        if filters.origin:
            stmt = stmt.where(FreightQuote.origin == filters.origin)
        if filters.destination:
            stmt = stmt.where(FreightQuote.destination == filters.destination)
        if filters.equipment:
            stmt = stmt.where(FreightQuote.equipment == filters.equipment)
        if filters.status:
            stmt = stmt.where(FreightQuote.status == filters.status)
        if filters.provider_party_id is not None:
            stmt = stmt.where(FreightQuote.provider_party_id == filters.provider_party_id)
        return await self.page(
            stmt,
            sort=[FreightQuote.created_at, FreightQuote.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def for_lane(
        self,
        *,
        origin: str,
        destination: str,
        equipment: str,
        statuses: Sequence[str],
        shipment_id: uuid.UUID | None = None,
    ) -> builtins.list[FreightQuote]:
        stmt = select(FreightQuote).where(
            FreightQuote.origin == origin,
            FreightQuote.destination == destination,
            FreightQuote.equipment == equipment,
            FreightQuote.status.in_(list(statuses)),
        )
        if shipment_id is not None:
            stmt = stmt.where(
                (FreightQuote.shipment_id == shipment_id) | FreightQuote.shipment_id.is_(None)
            )
        stmt = stmt.order_by(FreightQuote.created_at, FreightQuote.id)
        return list((await self.db.execute(stmt)).scalars())

    async def by_request_approval(self, approval_id: uuid.UUID) -> FreightQuote | None:
        stmt = select(FreightQuote).where(FreightQuote.request_approval_id == approval_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class FreightQuoteLineRepository(BaseRepository[FreightQuoteLine]):
    model = FreightQuoteLine

    async def for_quotes(
        self, quote_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[FreightQuoteLine]]:
        out: dict[uuid.UUID, builtins.list[FreightQuoteLine]] = defaultdict(list)
        if not quote_ids:
            return out
        stmt = (
            select(FreightQuoteLine)
            .where(FreightQuoteLine.quote_id.in_(list(quote_ids)))
            .order_by(FreightQuoteLine.quote_id, FreightQuoteLine.line_no)
        )
        for line in (await self.db.execute(stmt)).scalars():
            out[line.quote_id].append(line)
        return out

    async def replace(self, quote_id: uuid.UUID, lines: Sequence[FreightQuoteLine]) -> None:
        await self.db.execute(delete(FreightQuoteLine).where(FreightQuoteLine.quote_id == quote_id))
        self.db.add_all(list(lines))
        await self.db.flush()


class FreightPartyRepository:
    """Forwarders and shipping lines, and their contacts, from master data."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def freight_parties(self) -> builtins.list[Party]:
        stmt = (
            select(Party)
            .where(
                Party.archived_at.is_(None),
                Party.is_active.is_(True),
                Party.roles.overlap(list(FREIGHT_ROLES)),
            )
            .order_by(Party.legal_name, Party.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def email_contacts(self, party_id: uuid.UUID) -> builtins.list[Contact]:
        """Contacts with an email, primary first."""
        stmt = (
            select(Contact)
            .where(
                Contact.party_id == party_id,
                Contact.archived_at.is_(None),
                Contact.email.is_not(None),
            )
            .order_by(Contact.is_primary.desc(), Contact.created_at, Contact.id)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class FreightRepositories:
    quotes: FreightQuoteRepository
    lines: FreightQuoteLineRepository
    parties: PartyRepository
    contacts: ContactRepository
    freight_parties: FreightPartyRepository
    audit: AuditRepository
    events: EventRepository

    @classmethod
    def from_session(cls, db: AsyncSession) -> FreightRepositories:
        return cls(
            quotes=FreightQuoteRepository(db),
            lines=FreightQuoteLineRepository(db),
            parties=PartyRepository(db),
            contacts=ContactRepository(db),
            freight_parties=FreightPartyRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )
