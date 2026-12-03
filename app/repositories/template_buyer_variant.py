"""Buyer variants data access (ADR 0358): tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.party import Party
from app.models.template_buyer_variant import TemplateBuyerVariant
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class VariantRow:
    """A variant with the buyer's name and country, for the read model."""

    variant: TemplateBuyerVariant
    party_name: str
    party_country: str


class TemplateBuyerVariantRepository(BaseRepository[TemplateBuyerVariant]):
    model = TemplateBuyerVariant

    async def get_live(
        self, variant_id: uuid.UUID, *, lock: bool = False
    ) -> TemplateBuyerVariant | None:
        stmt = select(TemplateBuyerVariant).where(
            TemplateBuyerVariant.id == variant_id, TemplateBuyerVariant.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find_live(
        self, document_type_code: str, party_id: uuid.UUID
    ) -> TemplateBuyerVariant | None:
        stmt = select(TemplateBuyerVariant).where(
            TemplateBuyerVariant.document_type_code == document_type_code,
            TemplateBuyerVariant.party_id == party_id,
            TemplateBuyerVariant.archived_at.is_(None),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def try_add(self, variant: TemplateBuyerVariant) -> TemplateBuyerVariant | None:
        """Insert; None when another live variant for the same type and buyer won a race."""
        try:
            async with self.db.begin_nested():
                self.db.add(variant)
                await self.db.flush()
        except IntegrityError as exc:
            if "uq_template_buyer_variants_live" not in str(exc.orig):
                raise
            return None
        return variant

    async def row(self, variant: TemplateBuyerVariant) -> VariantRow:
        party = await self.db.get(Party, variant.party_id)
        assert party is not None  # the foreign key guarantees it
        return VariantRow(variant, party.display_name or party.legal_name, party.country)

    async def search(
        self,
        document_type_code: str,
        *,
        party_id: uuid.UUID | None,
        include_archived: bool,
    ) -> builtins.list[VariantRow]:
        stmt = (
            select(TemplateBuyerVariant, Party)
            .join(Party, Party.id == TemplateBuyerVariant.party_id)
            .where(TemplateBuyerVariant.document_type_code == document_type_code)
        )
        if party_id is not None:
            stmt = stmt.where(TemplateBuyerVariant.party_id == party_id)
        if not include_archived:
            stmt = stmt.where(TemplateBuyerVariant.archived_at.is_(None))
        stmt = stmt.order_by(
            func.lower(func.coalesce(func.nullif(Party.display_name, ""), Party.legal_name)),
            TemplateBuyerVariant.created_at,
            TemplateBuyerVariant.id,
        )
        rows = (await self.db.execute(stmt)).all()
        return [VariantRow(v, p.display_name or p.legal_name, p.country) for v, p in rows]
