"""Lead sources and the enquiries their leads became (ticket #316).

Tenant-scoped by RLS like every repository; the only cross-tenant read is `tenant_for_token` (the
SECURITY DEFINER function `tenant_for_lead_source`, migration 0532), which returns a tenant id and
nothing else.
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, func, or_, select, text
from sqlalchemy.sql.elements import ColumnElement

from app.models.lead_source import LeadSource
from app.models.orders import Requirement
from app.repositories.base import BaseRepository


@dataclass(frozen=True, slots=True)
class LeadKey:
    """What de-duplication compares of an enquiry made from a lead."""

    requirement_id: uuid.UUID
    lead_source_id: uuid.UUID | None
    source_ref: str | None
    email: str | None
    product: str | None
    received_at: datetime


def _normalized(value: ColumnElement[str]) -> ColumnElement[str]:
    """Case-folded, trimmed, inner whitespace collapsed (the SQL twin of `lead_text_key`)."""
    return func.lower(func.regexp_replace(func.btrim(value), r"\s+", " ", "g"))


class LeadSourceRepository(BaseRepository[LeadSource]):
    model = LeadSource

    async def search(
        self, *, include_archived: bool, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[LeadSource], str | None]:
        stmt: Select[LeadSource] = select(LeadSource)
        if not include_archived:
            stmt = stmt.where(LeadSource.archived_at.is_(None))
        return await self.page(
            stmt, sort=[LeadSource.created_at, LeadSource.id], cursor=cursor, limit=limit
        )

    async def get_one(self, source_id: uuid.UUID, *, lock: bool = False) -> LeadSource | None:
        stmt = select(LeadSource).where(LeadSource.id == source_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_token(self, token: str, *, lock: bool = False) -> LeadSource | None:
        stmt = select(LeadSource).where(LeadSource.token == token)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def tenant_for_token(self, token: str) -> uuid.UUID | None:
        """Which workspace holds a source with this token, whatever its state (no rows read)."""
        row = await self.db.execute(text("SELECT tenant_for_lead_source(:token)"), {"token": token})
        value = row.scalar_one_or_none()
        return uuid.UUID(str(value)) if value is not None else None

    async def name_taken(self, name: str, *, exclude: uuid.UUID | None = None) -> bool:
        stmt = select(LeadSource.id).where(
            func.lower(LeadSource.name) == name.strip().lower(),
            LeadSource.archived_at.is_(None),
        )
        if exclude is not None:
            stmt = stmt.where(LeadSource.id != exclude)
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def live(self) -> builtins.list[LeadSource]:
        stmt = select(LeadSource).where(LeadSource.archived_at.is_(None)).order_by(LeadSource.name)
        return list((await self.db.execute(stmt)).scalars())

    async def names(self, ids: builtins.list[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(LeadSource.id, LeadSource.name).where(LeadSource.id.in_(set(ids)))
        return {row.id: row.name for row in await self.db.execute(stmt)}

    # ---------------------------------------------------------------- enquiries from leads

    async def enquiry(self, requirement_id: uuid.UUID) -> Requirement | None:
        return await self.db.get(Requirement, requirement_id)

    async def lock_lead(self, key: str) -> None:
        """Serialise intake of the same lead (same source ref or email) inside the transaction."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )

    async def enquiry_by_source_ref(
        self, source_id: uuid.UUID, source_ref: str
    ) -> Requirement | None:
        """The enquiry this source already made from the lead with this reference (archived
        ones too: a redelivery must never make a second one)."""
        stmt = (
            select(Requirement)
            .where(
                Requirement.lead_source_id == source_id,
                Requirement.lead["source_ref"].astext == source_ref,
            )
            .order_by(Requirement.received_at, Requirement.id)
            .limit(1)
            .with_for_update()
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def enquiry_by_email_product(
        self, email: str, product: str, *, since: datetime
    ) -> Requirement | None:
        """A live enquiry made from a lead with this email and product text since `since`."""
        stmt = (
            select(Requirement)
            .where(
                Requirement.lead.is_not(None),
                Requirement.archived_at.is_(None),
                Requirement.received_at >= since,
                func.lower(func.btrim(Requirement.lead["email"].astext)) == email,
                _normalized(Requirement.lead["product"].astext) == product,
            )
            .order_by(Requirement.received_at.desc(), Requirement.id)
            .limit(1)
            .with_for_update()
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def lead_keys(self, *, since: datetime) -> builtins.list[LeadKey]:
        """What an import compares its rows with: every enquiry made from a lead with a source
        reference, and the live ones received since `since`."""
        stmt = select(
            Requirement.id,
            Requirement.lead_source_id,
            Requirement.lead["source_ref"].astext.label("source_ref"),
            Requirement.lead["email"].astext.label("email"),
            Requirement.lead["product"].astext.label("product"),
            Requirement.received_at,
        ).where(
            Requirement.lead.is_not(None),
            or_(
                Requirement.lead["source_ref"].astext.is_not(None),
                Requirement.archived_at.is_(None) & (Requirement.received_at >= since),
            ),
        )
        return [
            LeadKey(
                requirement_id=row.id,
                lead_source_id=row.lead_source_id,
                source_ref=row.source_ref,
                email=row.email,
                product=row.product,
                received_at=row.received_at,
            )
            for row in await self.db.execute(stmt)
        ]
