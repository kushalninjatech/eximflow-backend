"""Tax return uploads and their lines (#864), the registrations a return's tax id names, and the
open refund claims a return is checked against."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select

from app.db.entities import entity_scope
from app.models.company import CompanyRegistration
from app.models.payments import IncentiveClaim, Invoice
from app.models.tax_return import TaxReturnLine, TaxReturnUpload
from app.repositories.base import BaseRepository


@dataclass(frozen=True, slots=True)
class OpenClaim:
    claim: IncentiveClaim
    invoice: Invoice | None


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

    async def current_for_entity(
        self, *, entity_id: uuid.UUID, kind_code: str, period: str
    ) -> TaxReturnUpload | None:
        """The entity's newest current upload of the kind and period."""
        stmt = (
            select(TaxReturnUpload)
            .where(
                TaxReturnUpload.entity_id == entity_id,
                TaxReturnUpload.kind_code == kind_code,
                TaxReturnUpload.period == period,
                TaxReturnUpload.superseded_at.is_(None),
            )
            .order_by(TaxReturnUpload.created_at.desc(), TaxReturnUpload.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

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
    ) -> tuple[builtins.list[TaxReturnUpload], str | None]:
        stmt = select(TaxReturnUpload)
        if kind_code is not None:
            stmt = stmt.where(TaxReturnUpload.kind_code == kind_code)
        if period is not None:
            stmt = stmt.where(TaxReturnUpload.period == period)
        if entity_id is not None:
            stmt = stmt.where(TaxReturnUpload.entity_id == entity_id)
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
            select(IncentiveClaim, Invoice)
            .outerjoin(Invoice, Invoice.id == IncentiveClaim.invoice_id)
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
        return [OpenClaim(c, i) for c, i in (await self.db.execute(stmt)).all()]


class TaxReturnLineRepository(BaseRepository[TaxReturnLine]):
    model = TaxReturnLine

    async def add_lines(self, lines: Sequence[TaxReturnLine]) -> None:
        self.db.add_all(list(lines))
        await self.db.flush()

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
