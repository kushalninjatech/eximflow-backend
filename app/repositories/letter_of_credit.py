"""Letters of credit, their parsed documents/conditions and amendments (tenant-scoped)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.bank_constants import (
    DRAWN_STATUSES,
    LIVE_SUBMISSION_STATUSES,
    OPEN_DRAWING_STATUSES,
    BankSubmissionStatus,
)
from app.models.bank_submission import BankSubmission, BankSubmissionShipment
from app.models.entity import LegalEntity
from app.models.letter_of_credit import (
    LCAmendment,
    LCCondition,
    LCLink,
    LCRequiredDocument,
    LCScrutinyItem,
    LetterOfCredit,
)
from app.models.orders import PurchaseOrder, PurchaseOrderLine, SalesOrder
from app.models.party import Party, PartyAddress
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class LetterOfCreditRepository(BaseRepository[LetterOfCredit]):
    model = LetterOfCredit

    async def locked(self, lc_id: uuid.UUID) -> LetterOfCredit | None:
        stmt = (
            select(LetterOfCredit)
            .where(LetterOfCredit.id == lc_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_ids(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LetterOfCredit]:
        if not ids:
            return {}
        stmt = select(LetterOfCredit).where(LetterOfCredit.id.in_(list(ids)))
        return {lc.id: lc for lc in (await self.db.execute(stmt)).scalars()}

    async def get_by_number(self, lc_number: str) -> LetterOfCredit | None:
        stmt = select(LetterOfCredit).where(LetterOfCredit.lc_number == lc_number)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        shipment_id: uuid.UUID | None,
        status: str | None,
        cursor: str | None,
        limit: int | None,
        roles: Sequence[str] | None = None,
    ) -> tuple[list[LetterOfCredit], str | None]:
        stmt = select(LetterOfCredit)
        if shipment_id is not None:
            stmt = stmt.where(LetterOfCredit.shipment_id == shipment_id)
        if status:
            stmt = stmt.where(LetterOfCredit.status == status)
        if roles is not None:  # --- #349 import lc: beneficiary and/or applicant LCs
            stmt = stmt.where(LetterOfCredit.role.in_(list(roles)))
        return await self.page(
            stmt,
            sort=[LetterOfCredit.created_at, LetterOfCredit.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class LCRequiredDocumentRepository(BaseRepository[LCRequiredDocument]):
    model = LCRequiredDocument

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCRequiredDocument]:
        stmt = (
            select(LCRequiredDocument)
            .where(LCRequiredDocument.lc_id == lc_id)
            .order_by(LCRequiredDocument.position)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, lc_id: uuid.UUID, rows: Sequence[LCRequiredDocument]) -> None:
        await self.db.execute(delete(LCRequiredDocument).where(LCRequiredDocument.lc_id == lc_id))
        self.db.add_all(rows)
        await self.db.flush()


class LCConditionRepository(BaseRepository[LCCondition]):
    model = LCCondition

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCCondition]:
        stmt = select(LCCondition).where(LCCondition.lc_id == lc_id).order_by(LCCondition.position)
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, lc_id: uuid.UUID, rows: Sequence[LCCondition]) -> None:
        await self.db.execute(delete(LCCondition).where(LCCondition.lc_id == lc_id))
        self.db.add_all(rows)
        await self.db.flush()


class LCAmendmentRepository(BaseRepository[LCAmendment]):
    model = LCAmendment

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCAmendment]:
        stmt = (
            select(LCAmendment).where(LCAmendment.lc_id == lc_id).order_by(LCAmendment.amendment_no)
        )
        return list((await self.db.execute(stmt)).scalars())


class LCLinkRepository(BaseRepository[LCLink]):
    model = LCLink

    async def live_for(self, lc_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[LCLink]]:
        out: dict[uuid.UUID, list[LCLink]] = defaultdict(list)
        if not lc_ids:
            return out
        stmt = (
            select(LCLink)
            .where(LCLink.lc_id.in_(list(lc_ids)), LCLink.archived_at.is_(None))
            .order_by(LCLink.lc_id, LCLink.created_at, LCLink.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.lc_id].append(row)
        return out

    async def live_link(self, lc_id: uuid.UUID, link_id: uuid.UUID) -> LCLink | None:
        stmt = (
            select(LCLink)
            .where(LCLink.id == link_id, LCLink.lc_id == lc_id, LCLink.archived_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find_live(
        self, lc_id: uuid.UUID, link_type: str, target_id: uuid.UUID
    ) -> LCLink | None:
        column = LCLink.sales_order_id if link_type == "sales_order" else LCLink.shipment_id
        stmt = select(LCLink).where(
            LCLink.lc_id == lc_id, column == target_id, LCLink.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class LCScrutinyRepository(BaseRepository[LCScrutinyItem]):
    model = LCScrutinyItem

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCScrutinyItem]:
        stmt = select(LCScrutinyItem).where(LCScrutinyItem.lc_id == lc_id)
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, lc_id: uuid.UUID, rows: Sequence[LCScrutinyItem]) -> None:
        await self.db.execute(delete(LCScrutinyItem).where(LCScrutinyItem.lc_id == lc_id))
        self.db.add_all(rows)
        await self.db.flush()


@dataclass(frozen=True)
class DrawnTotals:
    drawn: Decimal = Decimal(0)
    settled: Decimal = Decimal(0)


class LCTradeRepository:
    """What other modules record against an LC: drawings (bank submissions), and the sales
    orders and shipments it can be linked to. Read-only."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def totals(self, lc_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, DrawnTotals]:
        """Drawn and settled per LC: one aggregate query for a page."""
        if not lc_ids:
            return {}
        drawn = [s.value for s in DRAWN_STATUSES]
        stmt = (
            select(
                BankSubmission.lc_id,
                func.coalesce(
                    func.sum(BankSubmission.amount).filter(BankSubmission.status.in_(drawn)), 0
                ),
                func.coalesce(
                    func.sum(
                        func.coalesce(BankSubmission.settled_amount, BankSubmission.amount)
                    ).filter(BankSubmission.status == BankSubmissionStatus.SETTLED.value),
                    0,
                ),
            )
            .where(BankSubmission.lc_id.in_(list(lc_ids)))
            .group_by(BankSubmission.lc_id)
        )
        totals = {
            row[0]: DrawnTotals(Decimal(row[1]), Decimal(row[2]))
            for row in (await self.db.execute(stmt)).all()
            if row[0] is not None
        }
        # --- #350 import lc presentations: what the applicant LC's supplier drew (ADR 0397 §9),
        # one more aggregate per page. Beneficiary LCs never have rows there.
        from app.core.rules_constants import (
            LC_PRESENTATION_DRAWN_STATUSES,
            LC_PRESENTATION_SETTLED_STATUSES,
        )
        from app.models.lc_presentation_received import LCPresentationReceived as Presented

        p_drawn = [s.value for s in LC_PRESENTATION_DRAWN_STATUSES]
        p_settled = [s.value for s in LC_PRESENTATION_SETTLED_STATUSES]
        presented = (
            select(
                Presented.letter_of_credit_id,
                func.coalesce(func.sum(Presented.amount).filter(Presented.status.in_(p_drawn)), 0),
                func.coalesce(
                    func.sum(Presented.amount).filter(Presented.status.in_(p_settled)), 0
                ),
            )
            .where(Presented.letter_of_credit_id.in_(list(lc_ids)))
            .group_by(Presented.letter_of_credit_id)
        )
        for lc_id, drawn_p, settled_p in (await self.db.execute(presented)).all():
            base = totals.get(lc_id, DrawnTotals())
            totals[lc_id] = DrawnTotals(
                base.drawn + Decimal(drawn_p), base.settled + Decimal(settled_p)
            )
        # --- end #350
        return totals

    async def drawings(self, lc_id: uuid.UUID) -> list[BankSubmission]:
        stmt = (
            select(BankSubmission)
            .where(BankSubmission.lc_id == lc_id)
            .order_by(BankSubmission.created_at, BankSubmission.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def drawing_counts(self, lc_id: uuid.UUID) -> tuple[int, int]:
        """(live: not cancelled or refused, open: submitted/forwarded/accepted)."""
        live = [s.value for s in LIVE_SUBMISSION_STATUSES]
        open_ = [s.value for s in OPEN_DRAWING_STATUSES]
        row = (
            await self.db.execute(
                select(
                    func.count(BankSubmission.id).filter(BankSubmission.status.in_(live)),
                    func.count(BankSubmission.id).filter(BankSubmission.status.in_(open_)),
                ).where(BankSubmission.lc_id == lc_id)
            )
        ).one()
        return int(row[0]), int(row[1])

    async def live_drawing_refs(self, lc_id: uuid.UUID) -> list[str]:
        live = [s.value for s in LIVE_SUBMISSION_STATUSES]
        stmt = (
            select(BankSubmission.ref)
            .where(BankSubmission.lc_id == lc_id, BankSubmission.status.in_(live))
            .order_by(BankSubmission.ref)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def drawings_covering(self, lc_id: uuid.UUID, shipment_id: uuid.UUID) -> list[str]:
        live = [s.value for s in LIVE_SUBMISSION_STATUSES]
        stmt = (
            select(BankSubmission.ref)
            .join(
                BankSubmissionShipment,
                BankSubmissionShipment.submission_id == BankSubmission.id,
            )
            .where(
                BankSubmission.lc_id == lc_id,
                BankSubmission.status.in_(live),
                BankSubmissionShipment.shipment_id == shipment_id,
            )
            .order_by(BankSubmission.ref)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def sales_order_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(SalesOrder.id, SalesOrder.ref).where(SalesOrder.id.in_(list(ids)))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def shipment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(
            Shipment.id.in_(list(ids)), Shipment.archived_at.is_(None)
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def shipments_naming(
        self, lc_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[Shipment]]:
        """Shipments whose own `lc_id` names the LC (set at creation or by a link)."""
        out: dict[uuid.UUID, list[Shipment]] = defaultdict(list)
        if not lc_ids:
            return out
        stmt = (
            select(Shipment)
            .where(Shipment.lc_id.in_(list(lc_ids)), Shipment.archived_at.is_(None))
            .order_by(Shipment.created_at, Shipment.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            if row.lc_id is not None:
                out[row.lc_id].append(row)
        return out

    async def shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        stmt = select(Shipment).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # --- #349 import lc (ADR 0397): what an applicant LC is built from and shows.

    async def purchase_order_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(PurchaseOrder.id, PurchaseOrder.ref).where(PurchaseOrder.id.in_(unique))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(Party.id, Party.legal_name).where(Party.id.in_(unique))
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}

    async def purchase_order(self, purchase_order_id: uuid.UUID) -> PurchaseOrder | None:
        """A live (not archived) purchase order."""
        stmt = select(PurchaseOrder).where(
            PurchaseOrder.id == purchase_order_id, PurchaseOrder.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def purchase_order_lines(self, purchase_order_id: uuid.UUID) -> list[PurchaseOrderLine]:
        stmt = (
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == purchase_order_id)
            .order_by(PurchaseOrderLine.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def party(self, party_id: uuid.UUID) -> Party | None:
        """A live (not archived) party."""
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def party_address(self, party_id: uuid.UUID) -> PartyAddress | None:
        """The party's default address (else its first live one)."""
        stmt = (
            select(PartyAddress)
            .where(PartyAddress.party_id == party_id, PartyAddress.archived_at.is_(None))
            .order_by(PartyAddress.is_default.desc(), PartyAddress.kind, PartyAddress.id)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def legal_entity(self, entity_id: uuid.UUID) -> LegalEntity | None:
        return await self.db.get(LegalEntity, entity_id)

    # --- end #349
