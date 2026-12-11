"""Tax return uploads and their lines (#864), the registrations a return's tax id names, and the
open refund claims a return is checked against."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.entities import entity_scope
from app.models.company import CompanyRegistration
from app.models.orders import SalesOrder
from app.models.payments import IncentiveClaim, Invoice
from app.models.tax_return import TaxReturnLine, TaxReturnUpload
from app.repositories.base import BaseRepository

# The keys two uploads of the same return and period collide on.
CONFLICT_KEYS = ("uq_tax_return_uploads_current", "uq_tax_return_uploads_version")


class TaxReturnUploadConflictError(Exception):
    """Another upload of the same (kind, tax id, period) was stored first."""


@dataclass(frozen=True, slots=True)
class OpenClaim:
    claim: IncentiveClaim
    invoice: Invoice | None
    # The branch the invoice's order bills from (#919), when it names one.
    bill_from_location_id: uuid.UUID | None = None


class TaxReturnRepository(BaseRepository[TaxReturnUpload]):
    model = TaxReturnUpload

    # ---------------------------------------------------------------- uploads

    async def current(
        self, *, kind_code: str, tax_id: str, period: str, lock: bool = False
    ) -> TaxReturnUpload | None:
        """The current (not superseded) upload for the key, whichever entity it is on."""
        stmt = (
            select(TaxReturnUpload)
            .where(
                TaxReturnUpload.kind_code == kind_code,
                TaxReturnUpload.tax_id == tax_id,
                TaxReturnUpload.period == period,
                TaxReturnUpload.superseded_at.is_(None),
            )
            .execution_options(entity_scope=False)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def current_for_entity_all(
        self, *, entity_id: uuid.UUID, kind_code: str, period: str, tax_id: str | None = None
    ) -> builtins.list[TaxReturnUpload]:
        """The entity's current uploads of the kind and period, one per tax id (#919), newest
        first; only the tax id's when given."""
        stmt = select(TaxReturnUpload).where(
            TaxReturnUpload.entity_id == entity_id,
            TaxReturnUpload.kind_code == kind_code,
            TaxReturnUpload.period == period,
            TaxReturnUpload.superseded_at.is_(None),
        )
        if tax_id is not None:
            stmt = stmt.where(TaxReturnUpload.tax_id == tax_id)
        stmt = stmt.order_by(TaxReturnUpload.created_at.desc(), TaxReturnUpload.id.desc())
        return list((await self.db.execute(stmt)).scalars())

    async def store(
        self,
        upload: TaxReturnUpload,
        lines: Sequence[TaxReturnLine],
        *,
        superseding: TaxReturnUpload | None,
        superseded_at: datetime,
    ) -> None:
        """Supersede the current version and add the new one with its lines, all in one
        savepoint: a concurrent upload of the same return that got there first rolls this one back
        and raises `TaxReturnUploadConflictError` (the request's transaction stays usable)."""
        try:
            async with self.db.begin_nested():
                if superseding is not None:
                    superseding.superseded_at = superseded_at
                    await self.db.flush()
                self.db.add(upload)
                await self.db.flush()
                self.db.add_all(list(lines))
                await self.db.flush()
        except IntegrityError as err:
            if any(key in str(err.orig) for key in CONFLICT_KEYS):
                raise TaxReturnUploadConflictError from err
            raise

    async def last_version(self, *, kind_code: str, tax_id: str, period: str) -> int:
        stmt = (
            select(func.max(TaxReturnUpload.version))
            .where(
                TaxReturnUpload.kind_code == kind_code,
                TaxReturnUpload.tax_id == tax_id,
                TaxReturnUpload.period == period,
            )
            .execution_options(entity_scope=False)
        )
        return int((await self.db.execute(stmt)).scalar_one() or 0)

    async def search(
        self,
        *,
        kind_code: str | None,
        period: str | None,
        entity_id: uuid.UUID | None,
        include_superseded: bool,
        cursor: str | None,
        limit: int | None,
        tax_id: str | None = None,
    ) -> tuple[builtins.list[TaxReturnUpload], str | None]:
        stmt = select(TaxReturnUpload)
        if kind_code is not None:
            stmt = stmt.where(TaxReturnUpload.kind_code == kind_code)
        if period is not None:
            stmt = stmt.where(TaxReturnUpload.period == period)
        if entity_id is not None:
            stmt = stmt.where(TaxReturnUpload.entity_id == entity_id)
        if tax_id is not None:
            stmt = stmt.where(TaxReturnUpload.tax_id == tax_id)
        if not include_superseded:
            stmt = stmt.where(TaxReturnUpload.superseded_at.is_(None))
        return await self.page(
            stmt,
            sort=[TaxReturnUpload.created_at, TaxReturnUpload.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- records

    async def entities_with_tax_id(self, type_code: str, number: str) -> builtins.list[uuid.UUID]:
        """The entities holding a live registration of `type_code` with this number (compared
        trimmed and upper-cased), across every entity of the workspace: the caller's own entity
        scope is checked afterwards, so a restricted member gets 403, not "unknown"."""
        stmt = (
            select(CompanyRegistration.entity_id)
            .where(
                CompanyRegistration.type_code == type_code,
                func.upper(func.trim(CompanyRegistration.number)) == number.strip().upper(),
                CompanyRegistration.archived_at.is_(None),
            )
            .distinct()
            .order_by(CompanyRegistration.entity_id)
            .execution_options(entity_scope=False)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def entity_registrations(
        self, entity_id: uuid.UUID, type_code: str
    ) -> builtins.list[tuple[str, uuid.UUID | None]]:
        """The entity's live registrations of the type as `(number, location_id)`, number
        trimmed and upper-cased (#919)."""
        stmt = (
            select(
                func.upper(func.trim(CompanyRegistration.number)),
                CompanyRegistration.location_id,
            )
            .where(
                CompanyRegistration.entity_id == entity_id,
                CompanyRegistration.type_code == type_code,
                CompanyRegistration.archived_at.is_(None),
            )
            .order_by(CompanyRegistration.number)
        )
        return [(n, loc) for n, loc in (await self.db.execute(stmt)).all()]

    def in_scope(self, entity_id: uuid.UUID) -> bool:
        """Whether the caller may work in the entity (always, unless limited to some)."""
        allowed = entity_scope(self.db.sync_session)
        return allowed is None or entity_id in allowed

    async def open_refund_claims(
        self,
        *,
        entity_id: uuid.UUID,
        programme_code: str,
        statuses: Sequence[str],
        start: date,
        end: date,
    ) -> builtins.list[OpenClaim]:
        """The entity's claims of the programme in these statuses that name a declaration in
        customs, whose invoice date (else the declaration date) falls in [start, end]."""
        when = func.coalesce(Invoice.issue_date, IncentiveClaim.declaration_date)
        stmt = (
            select(IncentiveClaim, Invoice, SalesOrder.bill_from_location_id)
            .outerjoin(Invoice, Invoice.id == IncentiveClaim.invoice_id)
            .outerjoin(SalesOrder, SalesOrder.id == Invoice.sales_order_id)
            .where(
                IncentiveClaim.entity_id == entity_id,
                IncentiveClaim.programme_code == programme_code,
                IncentiveClaim.status.in_(list(statuses)),
                IncentiveClaim.customs_declaration_id.is_not(None),
                when >= start,
                when <= end,
            )
            .order_by(IncentiveClaim.created_at, IncentiveClaim.id)
        )
        return [OpenClaim(c, i, loc) for c, i, loc in (await self.db.execute(stmt)).all()]

    async def bill_from_location(self, shipment_id: uuid.UUID) -> uuid.UUID | None:
        """The branch the shipment's invoice's order bills from, when it names one (#919)."""
        stmt = (
            select(SalesOrder.bill_from_location_id)
            .join(Invoice, Invoice.sales_order_id == SalesOrder.id)
            .where(
                Invoice.shipment_id == shipment_id, SalesOrder.bill_from_location_id.is_not(None)
            )
            .order_by(Invoice.created_at, Invoice.id)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class TaxReturnLineRepository(BaseRepository[TaxReturnLine]):
    model = TaxReturnLine

    async def lines(
        self, upload_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[TaxReturnLine], str | None]:
        stmt = select(TaxReturnLine).where(TaxReturnLine.upload_id == upload_id)
        return await self.page(
            stmt, sort=[TaxReturnLine.line_no, TaxReturnLine.id], cursor=cursor, limit=limit
        )

    async def all_lines(self, upload_id: uuid.UUID) -> builtins.list[TaxReturnLine]:
        stmt = (
            select(TaxReturnLine)
            .where(TaxReturnLine.upload_id == upload_id)
            .order_by(TaxReturnLine.line_no, TaxReturnLine.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_declaration(
        self,
        *,
        entity_id: uuid.UUID,
        kind_code: str,
        number: str,
        declared_on: date | None,
        port_code: str | None,
    ) -> builtins.list[tuple[TaxReturnLine, str]]:
        """The entity's current uploads' lines for one shipping bill, as `(line, tax id)`,
        newest upload first: the declaration number (trimmed, upper-cased) and, when known, its
        date and port (a number is unique only per port) (#955)."""
        stmt = (
            select(TaxReturnLine, TaxReturnUpload.tax_id)
            .join(TaxReturnUpload, TaxReturnUpload.id == TaxReturnLine.upload_id)
            .where(
                TaxReturnUpload.entity_id == entity_id,
                TaxReturnUpload.kind_code == kind_code,
                TaxReturnUpload.superseded_at.is_(None),
                func.upper(func.trim(TaxReturnLine.declaration_number)) == number.strip().upper(),
            )
            .order_by(
                TaxReturnUpload.created_at.desc(),
                TaxReturnUpload.id.desc(),
                TaxReturnLine.line_no,
                TaxReturnLine.id,
            )
        )
        if declared_on is not None:
            stmt = stmt.where(TaxReturnLine.declaration_date == declared_on)
        if port_code:
            stmt = stmt.where(
                func.upper(func.trim(TaxReturnLine.port_code)) == port_code.strip().upper()
            )
        return [(line, tax_id) for line, tax_id in (await self.db.execute(stmt)).all()]
