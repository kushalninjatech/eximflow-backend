"""AI credits read side for the workspace (ADR 0702): usage sums, the ledger page and credit
requests. RLS scopes every query to the session's tenant."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.ai_credits import CreditEntryKind, CreditRequestStatus
from app.core.exceptions import BadRequestError
from app.core.pagination import CursorValue, decode_cursor, encode_cursor
from app.models.ai_credits import AICreditEntry, AICreditRequest

BAD_CURSOR = "This page link is no longer valid. Reload the list."


@dataclass(frozen=True)
class UsageSum:
    key: str | None
    quantity: Decimal
    credits: Decimal  # charged + unfunded
    unfunded: Decimal


@dataclass(frozen=True)
class LedgerRow:
    entry: AICreditEntry
    request_reference: str | None


class AICreditReadRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------ usage

    async def _usage_by(
        self, column: InstrumentedAttribute[str | None], since: datetime
    ) -> list[UsageSum]:
        credits = func.coalesce(func.sum(-AICreditEntry.amount + AICreditEntry.unfunded), 0)
        stmt = (
            select(
                column,
                func.coalesce(func.sum(AICreditEntry.quantity), 0),
                credits,
                func.coalesce(func.sum(AICreditEntry.unfunded), 0),
            )
            .where(
                AICreditEntry.kind == CreditEntryKind.USAGE.value,
                AICreditEntry.created_at >= since,
            )
            .group_by(column)
            .order_by(credits.desc(), column)
        )
        rows = (await self.db.execute(stmt)).all()
        return [
            UsageSum(r[0], Decimal(r[1] or 0), Decimal(r[2] or 0), Decimal(r[3] or 0)) for r in rows
        ]

    async def usage_by_meter(self, since: datetime) -> list[UsageSum]:
        return await self._usage_by(AICreditEntry.meter, since)

    async def usage_by_feature(self, since: datetime) -> list[UsageSum]:
        return await self._usage_by(AICreditEntry.feature, since)

    # ------------------------------------------------------------ the ledger

    async def ledger_page(
        self, *, limit: int, cursor: str | None, kind: CreditEntryKind | None
    ) -> tuple[list[LedgerRow], str | None]:
        """Newest first, keyset on `(created_at, id)`. Raises `BadRequestError` on a bad cursor."""
        stmt = select(AICreditEntry, AICreditRequest.reference).outerjoin(
            AICreditRequest, AICreditRequest.id == AICreditEntry.credit_request_id
        )
        if kind is not None:
            stmt = stmt.where(AICreditEntry.kind == kind.value)
        if cursor is not None:
            values = decode_cursor(cursor, arity=2)
            at, last_id = values
            if not isinstance(at, datetime) or not isinstance(last_id, uuid.UUID):
                raise BadRequestError(BAD_CURSOR)
            stmt = stmt.where(
                or_(
                    AICreditEntry.created_at < at,
                    and_(AICreditEntry.created_at == at, AICreditEntry.id < last_id),
                )
            )
        stmt = stmt.order_by(AICreditEntry.created_at.desc(), AICreditEntry.id.desc()).limit(
            limit + 1
        )
        rows = (await self.db.execute(stmt)).all()
        more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = None
        if more:
            last = rows[-1][0]
            values_out: tuple[CursorValue, ...] = (last.created_at, last.id)
            next_cursor = encode_cursor(values_out)
        return [LedgerRow(r[0], r[1]) for r in rows], next_cursor

    # ------------------------------------------------------------ requests

    async def request_by_id(self, request_id: uuid.UUID) -> AICreditRequest | None:
        stmt = select(AICreditRequest).where(AICreditRequest.id == request_id).limit(1)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def open_request(self) -> AICreditRequest | None:
        stmt = (
            select(AICreditRequest)
            .where(AICreditRequest.status == CreditRequestStatus.OPEN.value)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_request(self, row: AICreditRequest) -> AICreditRequest | None:
        """Insert the request; None when another open request won the race (the partial unique
        index). Runs in a savepoint so the request transaction lives on."""
        try:
            async with self.db.begin_nested():
                self.db.add(row)
                await self.db.flush()
        except IntegrityError as exc:
            if "uq_ai_credit_requests_open" not in str(exc.orig):
                raise
            return None
        await self.db.refresh(row)
        return row
