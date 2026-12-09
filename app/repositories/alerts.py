"""Alerts feed data access (ADR 0700): the state rows people write (snooze, assign) and the
read-only queries the lot and registration sources run.

Every query on an entity-scoped model applies the member's entity scope explicitly (ADR 0130):
column selects are not reliably filtered by the ORM listener (the `DashboardRepository._in_scope`
pattern)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.alert_constants import MAX_PER_SOURCE
from app.core.buying_constants import LotStatus
from app.core.ids import new_id
from app.db.entities import entity_scope
from app.models.alert import AlertState
from app.models.buying import Lot
from app.models.company import CompanyRegistration
from app.models.product import Product
from app.repositories.base import BaseRepository


class AlertStateRepository(BaseRepository[AlertState]):
    model = AlertState

    async def by_keys(self, keys: Sequence[str]) -> dict[str, AlertState]:
        if not keys:
            return {}
        stmt = select(AlertState).where(AlertState.alert_key.in_(list(keys)))
        return {row.alert_key: row for row in (await self.db.execute(stmt)).scalars()}

    async def assigned_to(self, user_id: uuid.UUID) -> builtins.list[AlertState]:
        stmt = select(AlertState).where(AlertState.assignee_user_id == user_id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_or_create_locked(
        self,
        tenant_id: uuid.UUID,
        *,
        key: str,
        kind: str,
        subject_type: str,
        subject_id: uuid.UUID,
    ) -> AlertState:
        """The key's row, created when missing (two first writes at once don't collide: the
        insert does nothing when the row is there), locked for this transaction."""
        await self.db.execute(
            pg_insert(AlertState)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                alert_key=key,
                kind=kind,
                subject_type=subject_type,
                subject_id=subject_id,
                version=1,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "alert_key"])
        )
        stmt = (
            select(AlertState)
            .where(AlertState.alert_key == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one()


@dataclass(frozen=True)
class LotAlertRow:
    id: uuid.UUID
    ref: str
    unit: str
    expires_on: date
    free_qty: Decimal
    product_name: str


@dataclass(frozen=True)
class RegistrationAlertRow:
    id: uuid.UUID
    country: str
    type_code: str
    number: str
    valid_to: date


class AlertQueries:
    """Read-only queries for the alert sources, newest-urgent first, at most MAX_PER_SOURCE."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _in_scope(self, *models: Any) -> builtins.list[ColumnElement[bool]]:
        scope = entity_scope(self.db.sync_session)
        if scope is None:
            return []
        allowed = sorted(scope)
        return [m.entity_id.in_(allowed) for m in models]

    async def expiring_unallocated_lots(self, until: date) -> builtins.list[LotAlertRow]:
        """Lots with free stock (on hand minus allocated) that expire on or before `until`."""
        free = Lot.on_hand_qty - Lot.allocated_qty
        stmt = (
            select(Lot.id, Lot.ref, Lot.unit, Lot.expires_on, free, Product.name)
            .join(Product, Product.id == Lot.product_id)
            .where(
                Lot.status != LotStatus.REVERSED.value,
                Lot.expires_on.is_not(None),
                Lot.expires_on <= until,
                free > 0,
                *self._in_scope(Lot),
            )
            .order_by(Lot.expires_on, Lot.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            LotAlertRow(r[0], r[1], r[2], r[3], Decimal(r[4]), r[5])
            for r in (await self.db.execute(stmt)).all()
            if r[3] is not None
        ]

    async def expiring_registrations(self, until: date) -> builtins.list[RegistrationAlertRow]:
        stmt = (
            select(
                CompanyRegistration.id,
                CompanyRegistration.country,
                CompanyRegistration.type_code,
                CompanyRegistration.number,
                CompanyRegistration.valid_to,
            )
            .where(
                CompanyRegistration.archived_at.is_(None),
                CompanyRegistration.valid_to.is_not(None),
                CompanyRegistration.valid_to <= until,
                *self._in_scope(CompanyRegistration),
            )
            .order_by(CompanyRegistration.valid_to, CompanyRegistration.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            RegistrationAlertRow(r[0], r[1], r[2], r[3], r[4])
            for r in (await self.db.execute(stmt)).all()
            if r[4] is not None
        ]
