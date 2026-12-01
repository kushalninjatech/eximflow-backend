"""One tenant transaction with the repositories background handlers need, plus savepoints so one
failing handler doesn't undo the others' work."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cached_property
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.base import BaseRepository
from app.repositories.compose import ComposeRepositories
from app.repositories.follow_up import FollowUpRepositories
from app.repositories.intake import IntakeRepositories
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import ShipmentRepositories
from app.repositories.tracking_unit import TrackingUnit


class UnitOfWork:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    @cached_property
    def timers(self) -> TimerRepository:
        return TimerRepository(self._db)

    @cached_property
    def shipments(self) -> ShipmentRepositories:
        return ShipmentRepositories.from_session(self._db)

    @cached_property
    def approvals(self) -> ApprovalRepositories:
        return ApprovalRepositories.on(self._db)

    @cached_property
    def audit(self) -> AuditRepository:
        return AuditRepository(self._db)

    @cached_property
    def events(self) -> EventRepository:
        return EventRepository(self._db)

    def repo[R: BaseRepository[Any]](self, cls: type[R]) -> R:
        """Any repository on this transaction (handlers of other modules assemble their own)."""
        return cls(self._db)

    @cached_property
    def payments(self) -> PaymentRepositories:
        return PaymentRepositories.on(self._db)

    @cached_property
    def payment_lookups(self) -> PaymentLookups:
        return PaymentLookups.on(self._db)

    @cached_property
    def intake(self) -> IntakeRepositories:
        return IntakeRepositories(self._db)

    @cached_property
    def compose(self) -> ComposeRepositories:
        return ComposeRepositories.on(self._db)

    @cached_property
    def follow_ups(self) -> FollowUpRepositories:
        return FollowUpRepositories.on(self._db)

    @cached_property
    def tracking(self) -> TrackingUnit:
        """Tracking, freight and exception-plan repositories (shares `shipments`' session)."""
        return TrackingUnit.on(self._db)

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Everything inside is rolled back together if it raises; the outer transaction lives."""
        async with self._db.begin_nested():
            yield
