"""LC terms sheets (ADR 0137) and the reads that build and compare them, tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sell_constants import TermsSheetStatus
from app.models.lc_terms_sheet import LcTermsSheet
from app.models.letter_of_credit import LCLink, LCRequiredDocument, LetterOfCredit
from app.models.orders import Requirement, SalesOrder
from app.models.party import Party
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


class LcTermsSheetRepository(BaseRepository[LcTermsSheet]):
    model = LcTermsSheet

    async def locked(self, sheet_id: uuid.UUID) -> LcTermsSheet | None:
        stmt = (
            select(LcTermsSheet)
            .where(LcTermsSheet.id == sheet_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live(self, sales_order_id: uuid.UUID, *, lock: bool = False) -> LcTermsSheet | None:
        stmt = select(LcTermsSheet).where(
            LcTermsSheet.sales_order_id == sales_order_id,
            LcTermsSheet.status.in_([TermsSheetStatus.DRAFT.value, TermsSheetStatus.SENT.value]),
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_order(self, sales_order_id: uuid.UUID) -> builtins.list[LcTermsSheet]:
        stmt = (
            select(LcTermsSheet)
            .where(LcTermsSheet.sales_order_id == sales_order_id)
            .order_by(LcTermsSheet.revision_no.desc())
        )
        return builtins.list((await self.db.execute(stmt)).scalars())

    async def last(self, sales_order_id: uuid.UUID) -> LcTermsSheet | None:
        stmt = (
            select(LcTermsSheet)
            .where(LcTermsSheet.sales_order_id == sales_order_id)
            .order_by(LcTermsSheet.revision_no.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def best_for_orders(self, sales_order_ids: Sequence[uuid.UUID]) -> LcTermsSheet | None:
        """The live sheet an LC for these orders answers: a sent one before a draft, newest."""
        ids = builtins.list(set(sales_order_ids))
        if not ids:
            return None
        sent_first = case((LcTermsSheet.status == TermsSheetStatus.SENT.value, 0), else_=1)
        stmt = (
            select(LcTermsSheet)
            .where(
                LcTermsSheet.sales_order_id.in_(ids),
                LcTermsSheet.status.in_(
                    [TermsSheetStatus.DRAFT.value, TermsSheetStatus.SENT.value]
                ),
            )
            .order_by(sent_first, LcTermsSheet.updated_at.desc(), LcTermsSheet.id)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


@dataclass(frozen=True, slots=True)
class Company:
    name: str
    country: str


@dataclass(frozen=True, slots=True)
class PartyFacts:
    name: str
    country: str | None


class LcTermsLookupRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def company(self, tenant_id: uuid.UUID) -> Company:
        row = (
            await self.db.execute(
                select(func.coalesce(Tenant.legal_name, Tenant.name), Tenant.country).where(
                    Tenant.id == tenant_id
                )
            )
        ).one()
        return Company(row[0], row[1])

    async def party(self, party_id: uuid.UUID) -> PartyFacts | None:
        row = (
            await self.db.execute(
                select(Party.legal_name, Party.country).where(Party.id == party_id)
            )
        ).first()
        return PartyFacts(row[0], row[1]) if row is not None else None

    async def destination_port(self, requirement_id: uuid.UUID | None) -> str | None:
        if requirement_id is None:
            return None
        stmt = select(Requirement.destination_port).where(Requirement.id == requirement_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def lc(self, lc_id: uuid.UUID) -> LetterOfCredit | None:
        return await self.db.get(LetterOfCredit, lc_id)

    async def lc_orders(self, lc: LetterOfCredit) -> builtins.list[uuid.UUID]:
        """The sales orders an LC covers: its own and the ones linked to it (live links)."""
        stmt = select(LCLink.sales_order_id).where(
            LCLink.lc_id == lc.id,
            LCLink.archived_at.is_(None),
            LCLink.sales_order_id.is_not(None),
        )
        found = [r for r in (await self.db.execute(stmt)).scalars() if r is not None]
        if lc.sales_order_id is not None:
            found.append(lc.sales_order_id)
        return builtins.list(dict.fromkeys(found))

    async def lc_documents(self, lc_id: uuid.UUID) -> builtins.list[tuple[int, str]]:
        stmt = (
            select(LCRequiredDocument.position, LCRequiredDocument.document_type_code)
            .where(LCRequiredDocument.lc_id == lc_id)
            .order_by(LCRequiredDocument.position)
        )
        return [(r[0], r[1]) for r in (await self.db.execute(stmt)).all()]

    async def sales_order_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = builtins.list(set(ids))
        if not unique:
            return {}
        stmt = select(SalesOrder.id, SalesOrder.ref).where(SalesOrder.id.in_(unique))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}
