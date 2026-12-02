"""Sanctions screening as a hard check before a sales order is confirmed (ADRs 0132, 0235)."""

from __future__ import annotations

from app.services.confirm_guards import OrderToConfirm
from app.services.screening.service import PartyScreeningService


class SanctionsConfirmGuard:
    """Confirmation waits (409 `screening_unresolved`) while a party of the order has an undecided
    or confirmed-but-not-authorised match. Runs after the buyer-PO guard, before the credit check;
    approving a credit hold runs it again before the approval is used."""

    def __init__(self, screening: PartyScreeningService) -> None:
        self._screening = screening

    async def ensure_can_confirm(self, order: OrderToConfirm) -> None:
        await self._screening.ensure_sales_order_clear(order.sales_order_id)
