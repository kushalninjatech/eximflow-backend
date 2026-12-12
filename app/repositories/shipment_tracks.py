"""Status tracks (ADR 0071): the history of track moves, and the facts other modules record that
the coordinator derives moves from (receivables, realisation, incentive claims). Tenant-scoped
through RLS; only `ShipmentCoordinator` writes `shipment_track_changes`."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.bank_constants import LODGED_STATUSES
from app.core.customs_constants import (
    CLEARED_DECLARATION_STATUSES,
    LIVE_DECLARATION_STATUSES,
    CustomsDeclarationStatus,
)
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    SETTLED_INVOICE_STATUSES,
    IncentiveStatus,
    RealisationStatus,
)
from app.models.bank_submission import BankSubmission, BankSubmissionShipment
from app.models.customs import CustomsDeclaration
from app.models.payments import IncentiveClaim, Invoice, RealisationRecord
from app.models.shipment import ShipmentTrackChange
from app.repositories.base import BaseRepository

_ISSUED = [s.value for s in ISSUED_INVOICE_STATUSES]
_SETTLED = [s.value for s in SETTLED_INVOICE_STATUSES]
# Incentive claims nobody needs to act on any more.
CLOSED_CLAIMS = (
    IncentiveStatus.RECEIVED.value,
    IncentiveStatus.REJECTED.value,
    IncentiveStatus.EXPIRED.value,
)


@dataclass(frozen=True)
class MoneyFacts:
    invoices: int = 0
    invoices_with_payment: int = 0
    invoices_paid: int = 0
    realisations: int = 0
    realisations_complete: int = 0
    incentive_claims_open: int = 0


@dataclass(frozen=True)
class CustomsFacts:
    """ADR 0101: a declaration of the shipment's direction filed (number and date), cleared."""

    filed: bool = False
    cleared: bool = False


class ShipmentTrackChangeRepository(BaseRepository[ShipmentTrackChange]):
    model = ShipmentTrackChange

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, limit: int = 200
    ) -> builtins.list[ShipmentTrackChange]:
        stmt = (
            select(ShipmentTrackChange)
            .where(ShipmentTrackChange.shipment_id == shipment_id)
            .order_by(ShipmentTrackChange.at.desc(), ShipmentTrackChange.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def page_for_shipment(
        self,
        shipment_id: uuid.UUID,
        *,
        tracks: Sequence[str],
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ShipmentTrackChange], str | None]:
        """Newest first (UUIDv7 ids are time-ordered)."""
        stmt = select(ShipmentTrackChange).where(ShipmentTrackChange.shipment_id == shipment_id)
        if tracks:
            stmt = stmt.where(ShipmentTrackChange.track.in_(list(tracks)))
        return await self.page(
            stmt, sort=[ShipmentTrackChange.id], cursor=cursor, limit=limit, descending=True
        )


class TrackFactsRepository:
    """Read-only aggregates over other modules' tables, for one shipment."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def money(self, shipment_id: uuid.UUID) -> MoneyFacts:
        """Issued invoices only (a draft isn't invoiced yet; ADR 0102), settled = paid or fully
        credited; realisation records of undone matches don't count (ADR 0105)."""
        invoices = (
            await self.db.execute(
                select(
                    func.count(Invoice.id),
                    func.count(Invoice.id).filter(Invoice.settled_amount > 0),
                    func.count(Invoice.id).filter(Invoice.status.in_(_SETTLED)),
                ).where(
                    Invoice.shipment_id == shipment_id,
                    Invoice.status.in_(_ISSUED),
                )
            )
        ).one()
        realisations = (
            await self.db.execute(
                select(
                    func.count(RealisationRecord.id),
                    func.count(RealisationRecord.id).filter(
                        RealisationRecord.status == RealisationStatus.COMPLETE.value
                    ),
                ).where(
                    RealisationRecord.shipment_id == shipment_id,
                    RealisationRecord.status != RealisationStatus.CANCELLED.value,
                )
            )
        ).one()
        claims = (
            await self.db.execute(
                select(func.count(IncentiveClaim.id)).where(
                    IncentiveClaim.shipment_id == shipment_id,
                    IncentiveClaim.status.not_in(CLOSED_CLAIMS),
                )
            )
        ).scalar_one()
        return MoneyFacts(
            invoices=int(invoices[0]),
            invoices_with_payment=int(invoices[1]),
            invoices_paid=int(invoices[2]),
            realisations=int(realisations[0]),
            realisations_complete=int(realisations[1]),
            incentive_claims_open=int(claims),
        )

    async def customs(self, shipment_id: uuid.UUID, trade_direction: str) -> CustomsFacts:
        live = [s.value for s in LIVE_DECLARATION_STATUSES]
        cleared = [s.value for s in CLEARED_DECLARATION_STATUSES]
        row = (
            await self.db.execute(
                select(
                    func.count(CustomsDeclaration.id).filter(CustomsDeclaration.status.in_(live)),
                    func.count(CustomsDeclaration.id).filter(
                        CustomsDeclaration.status.in_(cleared)
                    ),
                ).where(
                    CustomsDeclaration.shipment_id == shipment_id,
                    CustomsDeclaration.trade_direction == trade_direction,
                )
            )
        ).one()
        return CustomsFacts(filed=int(row[0]) > 0, cleared=int(row[1]) > 0)

    # --- #38 trade flow (ADR 0301)
    async def declaration_exists(self, shipment_id: uuid.UUID) -> bool:
        """Any customs declaration on the shipment that wasn't cancelled (drafts included): the
        trade flow is locked from then on."""
        stmt = select(func.count(CustomsDeclaration.id)).where(
            CustomsDeclaration.shipment_id == shipment_id,
            CustomsDeclaration.status != CustomsDeclarationStatus.CANCELLED.value,
        )
        return int((await self.db.execute(stmt)).scalar_one()) > 0

    # --- end #38

    async def documents_lodged(self, shipment_id: uuid.UUID) -> bool:
        """A bill covering the shipment went to the bank (ADR 0101: documents `released`)."""
        stmt = (
            select(func.count(BankSubmission.id))
            .join(
                BankSubmissionShipment,
                BankSubmissionShipment.submission_id == BankSubmission.id,
            )
            .where(
                BankSubmissionShipment.shipment_id == shipment_id,
                BankSubmission.status.in_([s.value for s in LODGED_STATUSES]),
            )
        )
        return int((await self.db.execute(stmt)).scalar_one()) > 0
