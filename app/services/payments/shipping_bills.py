"""Seam to customs declarations for inward-remittance mapping (ADR 0104 §3).

Customs declarations (shipping bills, CUS-04) are built in parallel by the customs work and are
not on main. Remittance allocations may name one by id; this port resolves it. Until a reader over
`customs_declarations` is wired in `app/api/deps.py`, `NoShippingBills` finds none, and people map
remittances to the shipping bill's number, date and port as text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class ShippingBillRef:
    id: uuid.UUID
    number: str
    filed_on: date | None
    port_code: str | None
    shipment_id: uuid.UUID | None


class ShippingBillDirectory(Protocol):
    async def get(self, declaration_id: uuid.UUID) -> ShippingBillRef | None:
        """The export declaration with this id in the caller's workspace, else None."""
        ...


class NoShippingBills:
    """No customs declarations recorded yet: every id is unknown."""

    async def get(self, declaration_id: uuid.UUID) -> ShippingBillRef | None:
        del declaration_id
        return None
