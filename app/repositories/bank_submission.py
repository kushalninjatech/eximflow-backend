"""Bank submissions, the shipments and documents they cover, and bank discrepancies (ADR 0100),
tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.bank_constants import OPEN_DISCREPANCY_STATUSES, BankSubmissionStatus
from app.core.shipment_constants import MilestoneCode
from app.models.bank_submission import (
    BankDiscrepancy,
    BankSubmission,
    BankSubmissionDocument,
    BankSubmissionShipment,
)
from app.models.company import CompanyBankAccount
from app.models.document import Document
from app.models.party import Party
from app.models.shipment import Milestone, Shipment
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SubmissionFilters:
    route: str | None = None
    status: str | None = None
    lc_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    # Accepted bills past their maturity date (as of `today`).
    overdue_on: date | None = None


class BankSubmissionRepository(BaseRepository[BankSubmission]):
    model = BankSubmission

    async def locked(self, submission_id: uuid.UUID) -> BankSubmission | None:
        stmt = (
            select(BankSubmission)
            .where(BankSubmission.id == submission_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, filters: SubmissionFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[BankSubmission], str | None]:
        stmt = select(BankSubmission)
        if filters.route:
            stmt = stmt.where(BankSubmission.route == filters.route)
        if filters.status:
            stmt = stmt.where(BankSubmission.status == filters.status)
        if filters.lc_id is not None:
            stmt = stmt.where(BankSubmission.lc_id == filters.lc_id)
        if filters.shipment_id is not None:
            stmt = stmt.where(
                exists().where(
                    BankSubmissionShipment.submission_id == BankSubmission.id,
                    BankSubmissionShipment.shipment_id == filters.shipment_id,
                )
            )
        if filters.overdue_on is not None:
            stmt = stmt.where(
                BankSubmission.status == BankSubmissionStatus.ACCEPTED.value,
                BankSubmission.maturity_date < filters.overdue_on,
            )
        return await self.page(
            stmt,
            sort=[BankSubmission.created_at, BankSubmission.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class BankSubmissionShipmentRepository(BaseRepository[BankSubmissionShipment]):
    model = BankSubmissionShipment

    async def for_submissions(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[tuple[uuid.UUID, str]]]:
        """(shipment id, ref) per submission, in the order they were added."""
        out: dict[uuid.UUID, builtins.list[tuple[uuid.UUID, str]]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(BankSubmissionShipment.submission_id, Shipment.id, Shipment.ref)
            .join(Shipment, Shipment.id == BankSubmissionShipment.shipment_id)
            .where(BankSubmissionShipment.submission_id.in_(list(ids)))
            .order_by(BankSubmissionShipment.created_at, BankSubmissionShipment.id)
        )
        for row in (await self.db.execute(stmt)).all():
            out[row[0]].append((row[1], row[2]))
        return out

    async def replace(
        self, submission_id: uuid.UUID, rows: Sequence[BankSubmissionShipment]
    ) -> None:
        await self.db.execute(
            delete(BankSubmissionShipment).where(
                BankSubmissionShipment.submission_id == submission_id
            )
        )
        self.db.add_all(rows)
        await self.db.flush()


@dataclass(frozen=True)
class DocumentRow:
    document_id: uuid.UUID
    file_name: str
    document_type_code: str
    originals: int | None
    copies: int | None


class BankSubmissionDocumentRepository(BaseRepository[BankSubmissionDocument]):
    model = BankSubmissionDocument

    async def for_submissions(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[DocumentRow]]:
        out: dict[uuid.UUID, builtins.list[DocumentRow]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(
                BankSubmissionDocument.submission_id,
                Document.id,
                Document.original_filename,
                Document.document_type_code,
                BankSubmissionDocument.originals,
                BankSubmissionDocument.copies,
            )
            .join(Document, Document.id == BankSubmissionDocument.document_id)
            .where(BankSubmissionDocument.submission_id.in_(list(ids)))
            .order_by(BankSubmissionDocument.submission_id, BankSubmissionDocument.position)
        )
        for row in (await self.db.execute(stmt)).all():
            out[row[0]].append(DocumentRow(row[1], row[2], row[3], row[4], row[5]))
        return out

    async def replace(
        self, submission_id: uuid.UUID, rows: Sequence[BankSubmissionDocument]
    ) -> None:
        await self.db.execute(
            delete(BankSubmissionDocument).where(
                BankSubmissionDocument.submission_id == submission_id
            )
        )
        self.db.add_all(rows)
        await self.db.flush()


class BankDiscrepancyRepository(BaseRepository[BankDiscrepancy]):
    model = BankDiscrepancy

    async def for_submissions(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[BankDiscrepancy]]:
        out: dict[uuid.UUID, builtins.list[BankDiscrepancy]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(BankDiscrepancy)
            .where(BankDiscrepancy.submission_id.in_(list(ids)))
            .order_by(BankDiscrepancy.submission_id, BankDiscrepancy.created_at, BankDiscrepancy.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.submission_id].append(row)
        return out

    async def locked(
        self, submission_id: uuid.UUID, discrepancy_id: uuid.UUID
    ) -> BankDiscrepancy | None:
        stmt = (
            select(BankDiscrepancy)
            .where(
                BankDiscrepancy.id == discrepancy_id,
                BankDiscrepancy.submission_id == submission_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def open_count(self, submission_id: uuid.UUID) -> int:
        stmt = select(func.count(BankDiscrepancy.id)).where(
            BankDiscrepancy.submission_id == submission_id,
            BankDiscrepancy.status.in_([s.value for s in OPEN_DISCREPANCY_STATUSES]),
        )
        return int((await self.db.execute(stmt)).scalar_one())


@dataclass(frozen=True)
class PartyFacts:
    id: uuid.UUID
    name: str
    roles: builtins.list[str]
    archived: bool


class BankLookupRepository:
    """Read-only checks on records other modules own: parties, our bank accounts, shipments,
    documents, and when shipments first sailed (the presentation period, UCP 600 art. 14(c))."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def parties(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PartyFacts]:
        if not ids:
            return {}
        stmt = select(
            Party.id,
            func.coalesce(Party.display_name, Party.legal_name),
            Party.roles,
            Party.archived_at,
        ).where(Party.id.in_(list(ids)))
        return {
            row[0]: PartyFacts(row[0], row[1], list(row[2]), row[3] is not None)
            for row in (await self.db.execute(stmt)).all()
        }

    async def accounts(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[str, bool]]:
        """Label and archived flag of our bank accounts (never their encrypted details)."""
        if not ids:
            return {}
        stmt = select(
            CompanyBankAccount.id, CompanyBankAccount.label, CompanyBankAccount.archived_at
        ).where(CompanyBankAccount.id.in_(list(ids)))
        return {row[0]: (row[1], row[2] is not None) for row in (await self.db.execute(stmt)).all()}

    async def live_shipments(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        stmt = select(Shipment.id).where(Shipment.id.in_(list(ids)), Shipment.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars())

    async def documents(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        stmt = select(Document.id).where(Document.id.in_(list(ids)))
        return set((await self.db.execute(stmt)).scalars())

    async def first_sailed(self, submission_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, datetime]:
        """The earliest SAILED milestone among each submission's shipments."""
        if not submission_ids:
            return {}
        stmt = (
            select(BankSubmissionShipment.submission_id, func.min(Milestone.actual_at))
            .join(Milestone, Milestone.shipment_id == BankSubmissionShipment.shipment_id)
            .where(
                BankSubmissionShipment.submission_id.in_(list(submission_ids)),
                Milestone.code == MilestoneCode.SAILED.value,
                Milestone.actual_at.is_not(None),
            )
            .group_by(BankSubmissionShipment.submission_id)
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all() if row[1] is not None}

    async def tenant_timezone(self, tenant_id: uuid.UUID) -> str | None:
        stmt = select(Tenant.timezone).where(Tenant.id == tenant_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()
