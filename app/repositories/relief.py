"""Data access for the duty-relief authorisation ledgers (ADR 0376). Tenant-scoped by RLS; the
list is keyset-paginated by obligation due date; usage (what links have debited and discharged)
is aggregated in SQL, a page at a time."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.models.customs import CustomsDeclaration
from app.models.payments import IncentiveClaim, Invoice
from app.models.reference import Unit
from app.models.relief import (
    ReliefAuthorisation,
    ReliefAuthorisationItem,
    ReliefAuthorisationLink,
    ReliefLinkKind,
)
from app.repositories.base import BaseRepository


@dataclass(frozen=True, slots=True)
class ItemUsage:
    quantity: Decimal
    value: Decimal


@dataclass(frozen=True, slots=True)
class DeclarationValue:
    currency: str | None
    value: Decimal | None


class ReliefRepository(BaseRepository[ReliefAuthorisation]):
    model = ReliefAuthorisation

    # ================================================================ authorisations

    async def get_one(
        self, authorisation_id: uuid.UUID, *, lock: bool = False
    ) -> ReliefAuthorisation | None:
        stmt = select(ReliefAuthorisation).where(ReliefAuthorisation.id == authorisation_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find_live(
        self, pack_code: str, programme_code: str, number: str, *, lock: bool = False
    ) -> ReliefAuthorisation | None:
        """The live authorisation with this number under this programme."""
        stmt = select(ReliefAuthorisation).where(
            ReliefAuthorisation.pack_code == pack_code,
            ReliefAuthorisation.programme_code == programme_code,
            ReliefAuthorisation.number == number,
            ReliefAuthorisation.archived_at.is_(None),
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        statuses: Sequence[str] | None,
        pack_code: str | None,
        programme_code: str | None,
        due_before: date | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ReliefAuthorisation], str | None]:
        stmt = select(ReliefAuthorisation).where(ReliefAuthorisation.archived_at.is_(None))
        if statuses:
            stmt = stmt.where(ReliefAuthorisation.status.in_(statuses))
        if pack_code is not None:
            stmt = stmt.where(ReliefAuthorisation.pack_code == pack_code)
        if programme_code is not None:
            stmt = stmt.where(ReliefAuthorisation.programme_code == programme_code)
        if due_before is not None:
            stmt = stmt.where(ReliefAuthorisation.obligation_due_on <= due_before)
        return await self.page(
            stmt,
            sort=[ReliefAuthorisation.obligation_due_on, ReliefAuthorisation.id],
            cursor=cursor,
            limit=limit,
        )

    # ================================================================ items

    async def items(
        self, authorisation_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ReliefAuthorisationItem]]:
        out: dict[uuid.UUID, builtins.list[ReliefAuthorisationItem]] = defaultdict(list)
        if not authorisation_ids:
            return out
        stmt = (
            select(ReliefAuthorisationItem)
            .where(ReliefAuthorisationItem.authorisation_id.in_(authorisation_ids))
            .order_by(ReliefAuthorisationItem.line_no, ReliefAuthorisationItem.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.authorisation_id].append(row)
        return out

    async def add_item(self, item: ReliefAuthorisationItem) -> None:
        self.db.add(item)

    async def remove_items(self, authorisation_id: uuid.UUID) -> None:
        await self.db.execute(
            delete(ReliefAuthorisationItem).where(
                ReliefAuthorisationItem.authorisation_id == authorisation_id
            )
        )

    # ================================================================ links

    async def links(
        self, authorisation_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ReliefAuthorisationLink]]:
        out: dict[uuid.UUID, builtins.list[ReliefAuthorisationLink]] = defaultdict(list)
        if not authorisation_ids:
            return out
        stmt = (
            select(ReliefAuthorisationLink)
            .where(ReliefAuthorisationLink.authorisation_id.in_(authorisation_ids))
            .order_by(
                ReliefAuthorisationLink.document_date,
                ReliefAuthorisationLink.created_at,
                ReliefAuthorisationLink.id,
            )
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.authorisation_id].append(row)
        return out

    async def links_page(
        self, authorisation_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[ReliefAuthorisationLink], str | None]:
        stmt = select(ReliefAuthorisationLink).where(
            ReliefAuthorisationLink.authorisation_id == authorisation_id
        )
        return await _LinkPages(self.db).page(
            stmt,
            sort=[
                ReliefAuthorisationLink.document_date,
                ReliefAuthorisationLink.created_at,
                ReliefAuthorisationLink.id,
            ],
            cursor=cursor,
            limit=limit,
        )

    async def link(
        self, authorisation_id: uuid.UUID, link_id: uuid.UUID
    ) -> ReliefAuthorisationLink | None:
        stmt = select(ReliefAuthorisationLink).where(
            ReliefAuthorisationLink.id == link_id,
            ReliefAuthorisationLink.authorisation_id == authorisation_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def claim_link(self, claim_id: uuid.UUID) -> ReliefAuthorisationLink | None:
        """The link that follows a claim, on whichever authorisation it is."""
        stmt = (
            select(ReliefAuthorisationLink)
            .where(ReliefAuthorisationLink.claim_id == claim_id)
            .order_by(ReliefAuthorisationLink.created_at)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def link_count(self, authorisation_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            ReliefAuthorisationLink.authorisation_id == authorisation_id
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def item_link_count(self, authorisation_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            ReliefAuthorisationLink.authorisation_id == authorisation_id,
            ReliefAuthorisationLink.item_id.is_not(None),
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def manual_duplicate(
        self, authorisation_id: uuid.UUID, kind: str, document_ref: str, line_no: int
    ) -> bool:
        stmt = select(ReliefAuthorisationLink.id).where(
            ReliefAuthorisationLink.authorisation_id == authorisation_id,
            ReliefAuthorisationLink.kind == kind,
            func.upper(ReliefAuthorisationLink.document_ref) == document_ref.upper(),
            ReliefAuthorisationLink.line_no == line_no,
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def add_link(self, link: ReliefAuthorisationLink) -> ReliefAuthorisationLink:
        self.db.add(link)
        await self.db.flush()
        return link

    async def remove_link(self, link: ReliefAuthorisationLink) -> None:
        await self.db.delete(link)
        await self.db.flush()

    # ================================================================ usage (SQL aggregates)

    async def item_usage(
        self, authorisation_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ItemUsage]:
        """Per item: the quantity (in its unit) and value its import links have debited."""
        if not authorisation_ids:
            return {}
        lk = ReliefAuthorisationLink
        stmt = (
            select(
                lk.item_id,
                func.coalesce(func.sum(lk.quantity), 0),
                func.coalesce(func.sum(lk.value), 0),
            )
            .where(
                lk.authorisation_id.in_(authorisation_ids),
                lk.kind == ReliefLinkKind.IMPORT.value,
                lk.item_id.is_not(None),
            )
            .group_by(lk.item_id)
        )
        out: dict[uuid.UUID, ItemUsage] = {}
        for item_id, quantity, value in (await self.db.execute(stmt)).all():
            if item_id is not None:
                out[item_id] = ItemUsage(Decimal(quantity or 0), Decimal(value or 0))
        return out

    async def fulfilled(self, authorisation_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
        """Per authorisation: the value its export links have discharged."""
        if not authorisation_ids:
            return {}
        lk = ReliefAuthorisationLink
        stmt = (
            select(lk.authorisation_id, func.coalesce(func.sum(lk.value), 0))
            .where(
                lk.authorisation_id.in_(authorisation_ids),
                lk.kind == ReliefLinkKind.EXPORT.value,
            )
            .group_by(lk.authorisation_id)
        )
        return {row[0]: Decimal(row[1]) for row in (await self.db.execute(stmt)).all()}

    # ================================================================ lookups

    async def units(self) -> builtins.list[Unit]:
        return list((await self.db.execute(select(Unit))).scalars())

    async def declaration_exists(self, declaration_id: uuid.UUID) -> bool:
        stmt = select(CustomsDeclaration.id).where(CustomsDeclaration.id == declaration_id)
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def declaration_value(self, declaration_id: uuid.UUID) -> DeclarationValue | None:
        stmt = select(CustomsDeclaration.currency, CustomsDeclaration.value).where(
            CustomsDeclaration.id == declaration_id
        )
        row = (await self.db.execute(stmt)).one_or_none()
        return DeclarationValue(row[0], row[1]) if row is not None else None

    async def claim(self, claim_id: uuid.UUID) -> IncentiveClaim | None:
        stmt = select(IncentiveClaim).where(IncentiveClaim.id == claim_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def claims_naming(
        self, pack_code: str, programme_code: str, fact: str, number: str
    ) -> builtins.list[IncentiveClaim]:
        """Relief claims whose authorisation fact names this number (the rescan on create)."""
        stmt = (
            select(IncentiveClaim)
            .where(
                IncentiveClaim.pack_code == pack_code,
                IncentiveClaim.programme_code == programme_code,
                func.trim(IncentiveClaim.declaration_data[fact].astext) == number,
            )
            .order_by(IncentiveClaim.created_at, IncentiveClaim.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        stmt = select(Invoice).where(Invoice.id == invoice_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class _LinkPages(BaseRepository[ReliefAuthorisationLink]):
    """Keyset pages of one authorisation's links."""

    model = ReliefAuthorisationLink
