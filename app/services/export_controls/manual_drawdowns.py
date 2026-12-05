"""Export licence drawdowns by hand (#510, ADR 0455 §5): the manual twin of the clearance hook.

A cleared customs declaration can't be cancelled (ADR 0098), so the hook's give-back never runs
for a shipment shut out after clearance, a wrong licence linked or a short shipment found later.
Here a person corrects the register on the licence page (ECL-02):

- **Give back** (`trade:write` on the route + `approvals:decide` here): marks one drawdown of
  either source reversed with who and why, and lowers the licence's used amounts by its amounts,
  never below zero. The customs declaration is left as it is (it really was cleared), and the hook
  never draws that licence and shipment line again (`ExportControlLookups.given_back_by_hand`).
- **Record by hand** (`trade:write`): a `manual` drawdown in the licence's currency and unit with
  a note, raising the used amounts. Used may pass a cap: the licence then shows `exhausted`.

A drawdown row is never edited except its reversal fields (ADR 0284 §3). Both writes lock the
licence first, then the drawdown, check status before version (a retried give-back with the old
ETag gets 409 `drawdown_already_reversed`), bump the licence's `version`, and are audited on the
licence with the hook's `export_licence.*` event plus `by_hand: true`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.export_control_constants import DrawdownSource
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.export_controls import ExportLicence, ExportLicenceDrawdown
from app.models.shipment import Shipment
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_control_decisions import ExportControlLookups
from app.repositories.export_controls import (
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from app.schemas.export_controls import DrawdownCreate, DrawdownReverse
from app.services.export_controls import ExportLicenceRead
from app.services.export_controls.licence_service import ExportLicenceService
from app.services.payments.money import fits_minor_unit
from app.services.record_support import jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "export_licence"


@dataclass(frozen=True)
class ManualDrawdownRepositories:
    licences: ExportLicenceRepository
    drawdowns: ExportLicenceDrawdownRepository
    lookups: ExportControlLookups
    audit: AuditRepository
    events: EventRepository


class ManualDrawdownService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ManualDrawdownRepositories,
        licences: ExportLicenceService,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        # The licence read (balances, status, drawdowns) is the register's own.
        self._licences = licences
        self._permissions = permissions

    async def give_back(
        self,
        licence_id: uuid.UUID,
        drawdown_id: uuid.UUID,
        data: DrawdownReverse,
        *,
        expected_version: int,
    ) -> ExportLicenceRead:
        """Give one drawdown back to its licence: 403 → 404 → 409 → 412, then write."""
        if Permission.APPROVALS_DECIDE not in self._permissions:
            raise PermissionDeniedError(
                copy.EXPORT_LICENCE_DRAWDOWNS["reverse_forbidden"],
                details={"code": "drawdown_reverse_forbidden"},
            )
        licence = await self._licence(licence_id)
        row = await self._r.drawdowns.get_for_licence(licence.id, drawdown_id, lock=True)
        if row is None:
            raise NotFoundError(
                copy.EXPORT_LICENCE_DRAWDOWNS["drawdown_not_found"],
                context={"drawdown_id": str(drawdown_id)},
                details={"code": "drawdown_not_found"},
            )
        ensure_not_archived(licence.archived_at)
        if row.reversed_at is not None:
            raise ConflictError(
                copy.EXPORT_LICENCE_DRAWDOWNS["already_reversed"],
                context={"drawdown_id": str(row.id)},
                details={
                    "code": "drawdown_already_reversed",
                    "reversed_at": jsonable(row.reversed_at),
                },
            )
        ensure_version(expected_version, licence.version)
        row.reversed_at = clock.now()
        row.reversed_by = self._ctx.actor_id
        row.reversal_reason = data.reason
        await self._r.lookups.flush()
        shipment = await self._r.lookups.shipment(row.shipment_id)
        await self._apply(
            licence,
            row,
            sign=Decimal(-1),
            summary=copy.EXPORT_LICENCE_DRAWDOWNS["given_back"].format(
                number=licence.number, ref=shipment.ref if shipment else "", reason=data.reason
            ),
            event="export_licence.drawdown_reversed",
            extra={"reason": data.reason},
        )
        return await self._licences.get(licence.id)

    async def record(
        self, licence_id: uuid.UUID, data: DrawdownCreate, *, expected_version: int
    ) -> ExportLicenceRead:
        """Record what a shipment (line) used of the licence: 404 → 409 → 412 → 422, then write."""
        licence = await self._licence(licence_id)
        ensure_not_archived(licence.archived_at)
        ensure_version(expected_version, licence.version)
        shipment = await self._check(licence, data)
        row = await self._r.lookups.add_drawdown(
            ExportLicenceDrawdown(
                tenant_id=self._ctx.tenant_id,
                licence_id=licence.id,
                shipment_id=shipment.id,
                shipment_line_id=data.shipment_line_id,
                quantity=data.quantity,
                value=data.value,
                currency=licence.currency if data.value is not None else None,
                created_by=self._ctx.actor_id,
                source=DrawdownSource.MANUAL.value,
                note=data.note,
            )
        )
        # As stored (NUMERIC(18,4)): the event carries the amounts the hook's would.
        await self._r.drawdowns.refresh(row)
        await self._apply(
            licence,
            row,
            sign=Decimal(1),
            summary=copy.EXPORT_LICENCE_DRAWDOWNS["recorded_by_hand"].format(
                number=licence.number, ref=shipment.ref, note=data.note
            ),
            event="export_licence.drawn",
            extra={"note": data.note},
        )
        return await self._licences.get(licence.id)

    # ---------------------------------------------------------------- checks

    async def _licence(self, licence_id: uuid.UUID) -> ExportLicence:
        """The licence under a row lock; 404 when missing or outside a member's entities (the
        register's own rule, `ExportLicenceService._licence`)."""
        row = await self._r.licences.get_one(licence_id, lock=True)
        scope = self._ctx.entity_scope
        if row is None or (scope is not None and row.entity_id not in scope):
            raise NotFoundError(
                copy.EXPORT_CONTROLS["licence_not_found"],
                context={"licence_id": str(licence_id)},
            )
        return row

    async def _check(self, licence: ExportLicence, data: DrawdownCreate) -> Shipment:
        if data.value is None and data.quantity is None:
            raise self._unprocessable("amount_required", "drawdown_amount_required")
        if data.value is not None and licence.currency is None:
            raise self._unprocessable("value_not_tracked", "drawdown_value_not_tracked")
        if data.quantity is not None and licence.quantity_unit is None:
            raise self._unprocessable("quantity_not_tracked", "drawdown_quantity_not_tracked")
        if (
            data.value is not None
            and licence.currency is not None
            and not fits_minor_unit(data.value, licence.currency)
        ):
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["amount_precision"].format(currency=licence.currency),
                details={"code": "amount_precision", "field": "value"},
            )
        shipment = await self._r.lookups.shipment(data.shipment_id)
        if (
            shipment is None
            or shipment.trade_direction != TradeDirection.EXPORT.value
            or shipment.entity_id != licence.entity_id
        ):
            raise self._unprocessable("shipment_invalid", "drawdown_shipment_invalid")
        if data.shipment_line_id is not None:
            lines = await self._r.lookups.shipment_lines(shipment.id)
            if all(ln.id != data.shipment_line_id for ln in lines):
                raise self._unprocessable("line_invalid", "drawdown_line_invalid")
        return shipment

    # ---------------------------------------------------------------- writes

    async def _apply(
        self,
        licence: ExportLicence,
        row: ExportLicenceDrawdown,
        *,
        sign: Decimal,
        summary: str,
        event: str,
        extra: dict[str, Any],
    ) -> None:
        """Move the licence's used amounts by the row's (never below zero, as the hook's
        `_apply`), bump its version, audit and emit the hook's event shape with `by_hand`."""
        value = (row.value or Decimal(0)) * sign
        quantity = (row.quantity or Decimal(0)) * sign
        before = {"value_used": licence.value_used, "quantity_used": licence.quantity_used}
        licence.value_used = max(licence.value_used + value, Decimal(0))
        licence.quantity_used = max(licence.quantity_used + quantity, Decimal(0))
        licence.version += 1
        licence.updated_by = self._ctx.actor_id
        await self._r.lookups.flush()
        await self._r.licences.refresh(licence)
        changes = {
            k: {"from": jsonable(v), "to": jsonable(getattr(licence, k))}
            for k, v in before.items()
            if v != getattr(licence, k)
        }
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=licence.id,
            summary=summary[:500],
            changes=changes or None,
        )
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=licence.id,
            payload={
                "licence_id": str(licence.id),
                "number": licence.number,
                "regime": licence.regime,
                "shipment_id": str(row.shipment_id),
                "drawdown_ids": [str(row.id)],
                "value": jsonable(abs(value)) if value else None,
                "currency": licence.currency if value else None,
                "quantity": jsonable(abs(quantity)) if quantity else None,
                "quantity_unit": licence.quantity_unit if quantity else None,
                "by_hand": True,
                **extra,
            },
        )

    @staticmethod
    def _unprocessable(message: str, code: str) -> UnprocessableError:
        return UnprocessableError(copy.EXPORT_LICENCE_DRAWDOWNS[message], details={"code": code})
