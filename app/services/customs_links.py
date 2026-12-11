"""Keeping money records in step with customs declarations (ADR 0104 amendment 2).

Incentive claims, realisation records and IRM mappings name the export declaration they concern
and keep a copy of its number and date (and the claim, of its facts). When customs records a
change to a declaration (filed, amended, an LEO / EGM / out-of-charge, cancelled) this module, an
in-transaction subscriber to the customs module's domain events (ADR 0076's hooks), refreshes
those copies in the same transaction:

- claims are re-linked and re-evaluated (an EGM recorded later clears `egm_pending` at once; a
  cancelled declaration keeps the link and blocks the claim with `declaration_cancelled`);
- open realisation records and live IRM mappings take the amended number, date and port.

Everything is idempotent (a record that ends up as it was is not touched) and audited with the
field changes. The customs module knows nothing of this: it only appends its events.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core import copy
from app.core.constants import AuditAction
from app.core.logging import get_logger
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.customs import (
    CustomsDeclarationEventRepository,
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
)
from app.repositories.event_hooks import HookScope
from app.repositories.payments import (
    PaymentLookups,
    PaymentRepositories,
    ShippingBillLookupRepository,
)
from app.repositories.shipment import ShipmentRepositories
from app.services.customs_declaration_service import CustomsDeclarationService
from app.services.customs_shipping_bills import CustomsShippingBills
from app.services.incentive_service import IncentiveService, RefundPrecheckSource  # --- #881
from app.services.payments.shipping_bills import ShippingBillDirectory
from app.services.payments_support import REALISATION, ShipmentSignals
from app.services.record_support import jsonable
from app.services.shipments.coordinator import ShipmentCoordinator

log = get_logger("customs_links")

HOOK_NAME = "money.customs_links"
# The customs module's events that can change what money records copied from a declaration.
EVENT_TYPES = frozenset(
    {
        "customs_declaration.created",
        "customs_declaration.updated",
        "customs_declaration.event_recorded",
        "customs_declaration.cancelled",
    }
)
REMITTANCE = SubjectType.INWARD_REMITTANCE.value


class CustomsLinkService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: PaymentRepositories,
        lookups: PaymentLookups,
        bills: ShippingBillDirectory,
        incentives: IncentiveService,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._l = lookups
        self._bills = bills
        self._incentives = incentives

    async def refresh(self, declaration_id: uuid.UUID, shipment_id: uuid.UUID) -> dict[str, int]:
        """Bring every money record that names the declaration up to date. Returns how many
        claims, realisation records and IRM mappings changed."""
        # #703: a filed declaration that declares a programme opens the shipment's missing claim.
        opened = await self._incentives.open_from_declaration(declaration_id, shipment_id)
        refreshed = await self._incentives.refresh_declaration(declaration_id, shipment_id)
        claims = [*opened, *(c for c in refreshed if c not in opened)]
        bill = await self._bills.get(declaration_id)
        records = mappings = 0
        if bill is not None:  # cancelled or withdrawn: what was copied stays as recorded
            for record in await self._r.realisation.open_for_declaration(declaration_id):
                changes = _put(record, declaration_ref=bill.number, declaration_date=bill.filed_on)
                if not changes:
                    continue
                record.version += 1
                record.updated_by = self._ctx.actor_id
                records += 1
                await self._l.audit.record(
                    self._ctx,
                    action=AuditAction.UPDATE,
                    subject_type=REALISATION,
                    subject_id=record.id,
                    summary=f"Shipping bill {bill.number} updated from customs",
                    changes=changes,
                )
            for row in await self._r.remittance_allocations.live_for_declaration(declaration_id):
                changes = _put(
                    row,
                    declaration_ref=bill.number,
                    declaration_date=bill.filed_on,
                    port_code=bill.port_code or row.port_code,
                )
                if not changes:
                    continue
                row.updated_by = self._ctx.actor_id
                mappings += 1
                await self._l.audit.record(
                    self._ctx,
                    action=AuditAction.UPDATE,
                    subject_type=REMITTANCE,
                    subject_id=row.remittance_id,
                    summary=f"Mapping to shipping bill {bill.number} updated from customs",
                    changes={"allocation": str(row.id), **changes},
                )
            await self._r.realisation.flush()
        if claims or records or mappings:
            await self._l.events.append(
                self._ctx,
                type="money.customs_refreshed",
                subject_type=SubjectType.CUSTOMS_DECLARATION.value,
                subject_id=declaration_id,
                payload={
                    "label": copy.PAYMENT_EVENTS["money.customs_refreshed"],
                    "claims": len(claims),
                    "realisations": records,
                    "remittance_mappings": mappings,
                },
            )
        return {"claims": len(claims), "realisations": records, "remittance_mappings": mappings}


def _put(row: Any, **values: Any) -> dict[str, Any]:
    """Set the values that differ; their changes for the audit entry."""
    changes: dict[str, Any] = {}
    for field, value in values.items():
        before = getattr(row, field)
        if before != value:
            changes[field] = {"from": jsonable(before), "to": jsonable(value)}
            setattr(row, field, value)
    return changes


# --- #881 pre-check blockers
def _refund_precheck(
    scope: HookScope, ctx: TenantContext, bills: ShippingBillDirectory, lookups: PaymentLookups
) -> RefundPrecheckSource:
    """A refresh re-evaluates the claims: it keeps their tax-return blockers too."""
    from app.repositories.entity import LegalEntityRepository
    from app.repositories.tax_return import TaxReturnLineRepository, TaxReturnRepository
    from app.services.tax_returns.precheck import RefundPrecheck
    from app.services.tax_returns.service import TaxReturnService

    return RefundPrecheck(
        TaxReturnService(
            ctx,
            scope.repo(TaxReturnRepository),
            scope.repo(TaxReturnLineRepository),
            scope.repo(LegalEntityRepository),
            bills,
            lookups.audit,
            lookups.events,
        )
    )


# --- end #881


def build(scope: HookScope, ctx: TenantContext) -> CustomsLinkService:
    """The service on the event's own session (hooks never open one)."""
    repos = scope.repo(PaymentRepositories.on)
    lookups = scope.repo(PaymentLookups.on)
    declarations = CustomsDeclarationService(
        ctx,
        scope.repo(CustomsDeclarationRepository),
        scope.repo(CustomsDeclarationLineRepository),
        scope.repo(CustomsDeclarationEventRepository),
        scope.repo(CustomsLookupRepository),
        lookups.audit,
        lookups.events,
    )
    bills = CustomsShippingBills(declarations, scope.repo(ShippingBillLookupRepository))
    signals = ShipmentSignals(
        ShipmentCoordinator(ctx, scope.repo(ShipmentRepositories.from_session)), repos.invoices
    )
    # A refresh from customs never drafts broker amendments: that stays a person's write.
    incentives = IncentiveService(
        ctx,
        repos,
        lookups,
        None,
        amounts_visible=True,
        signals=signals,
        draft_amendments=False,
        shipping_bills=bills,
        precheck=_refund_precheck(scope, ctx, bills, lookups),  # --- #881
    )
    return CustomsLinkService(ctx, repos, lookups, bills, incentives)


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    shipment = event.payload.get("shipment_id")
    if event.subject_id is None or not isinstance(shipment, str):
        return
    counts = await build(scope, ctx).refresh(event.subject_id, uuid.UUID(shipment))
    if any(counts.values()):
        log.info("money_refreshed_from_customs", declaration_id=str(event.subject_id), **counts)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, _hook)
