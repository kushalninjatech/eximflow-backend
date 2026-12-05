"""Export controls as a hard check before a sales order is confirmed (#116, ADR 0284)."""

from __future__ import annotations

from app.services.confirm_guards import OrderToConfirm
from app.services.export_controls.decision_service import ExportControlDecisionService


class ExportControlConfirmGuard:
    """Confirmation waits (409 `export_control_unresolved`, with `details.problems` per line and
    regime) while a line's product isn't classified, has no decision, lacks a covering licence
    with balance, or has a "yes" catch-all answer nobody overrode. Runs after the sanctions guard,
    before the credit check; a workspace whose seller pack declares no regime is never held."""

    def __init__(self, checks: ExportControlDecisionService) -> None:
        self._checks = checks

    async def ensure_can_confirm(self, order: OrderToConfirm) -> None:
        await self._checks.ensure_order_clear(order.sales_order_id)
