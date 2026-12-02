"""Hard checks before a sales order is confirmed (ADRs 0132, 0136): each guard refuses (409) or
lets the confirmation go on. `SalesOrderService` runs them in order (the buyer PO's differences,
then sanctions screening), before the credit check; the first that refuses answers.

A guard gets the order's identity, customer and legal entity, so it needs no read of its own to
know whom the order is for.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class OrderToConfirm:
    sales_order_id: uuid.UUID
    ref: str
    customer_id: uuid.UUID
    entity_id: uuid.UUID


class ConfirmGuard(Protocol):
    """Raises (409, with a `details.code`) when the order may not be confirmed yet."""

    async def ensure_can_confirm(self, order: OrderToConfirm) -> None: ...
