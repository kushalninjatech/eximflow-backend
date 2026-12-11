"""Port to customs declarations for the money module (ADR 0104 §3, amended at the Build 2 merge).

Inward-remittance mappings, realisation records and incentive claims name the export declaration
(India: the shipping bill) they concern. The customs module owns declarations (ADR 0098); the money
module reads them through this port only: by id, by number, or a shipment's. `CustomsShippingBills`
(`app/services/customs_shipping_bills.py`) is the implementation wired in `app/api/deps.py`;
`NoShippingBills` stands in where no customs data exists (unit tests).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol

from app.services.payments.certificates import normalise_ref


@dataclass(frozen=True)
class ShippingBillRef:
    """A live export declaration (filed, cleared or completed) as the money module needs it."""

    id: uuid.UUID
    number: str
    filed_on: date | None
    port_code: str | None
    shipment_id: uuid.UUID
    status: str
    # The declared value (FOB for an Indian shipping bill) and its base-currency amount.
    value_basis: str | None = None
    currency: str | None = None
    value: Decimal | None = None
    base_currency: str | None = None
    base_value: Decimal | None = None
    # Clearance (India: LEO) and exit (India: EGM) dates.
    cleared_on: date | None = None
    exited_on: date | None = None
    # Pack facts the incentive rules read (India: rodtep_claimed, drawback_claimed, egm_filed).
    facts: Mapping[str, object] = field(default_factory=dict)
    # The exporter's tax registration declared on the bill (India: the GSTIN), when it names one.
    gstin: str | None = None

    def same_number(self, number: str, filed_on: date | None = None) -> bool:
        """Numbers compare punctuation- and case-insensitively; dates only when both are known."""
        if normalise_ref(number) != normalise_ref(self.number):
            return False
        return filed_on is None or self.filed_on is None or filed_on == self.filed_on


class ShippingBillDirectory(Protocol):
    async def get(self, declaration_id: uuid.UUID) -> ShippingBillRef | None:
        """The live export declaration with this id in the caller's workspace, else None."""
        ...

    async def find(self, number: str, filed_on: date | None = None) -> list[ShippingBillRef]:
        """Live export declarations with this number (and date, when given)."""
        ...

    async def for_shipment(self, shipment_id: uuid.UUID) -> list[ShippingBillRef]:
        """A shipment's live export declarations, oldest first."""
        ...

    async def status(self, declaration_id: uuid.UUID) -> str | None:
        """Any declaration's status (draft, filed, ..., cancelled); None when there is none."""
        ...


def single(found: list[ShippingBillRef]) -> ShippingBillRef | None:
    """The one declaration a reference names; None when there is none or more than one."""
    return found[0] if len(found) == 1 else None


class NoShippingBills:
    """No customs declarations: every lookup finds nothing."""

    async def get(self, declaration_id: uuid.UUID) -> ShippingBillRef | None:
        del declaration_id
        return None

    async def find(self, number: str, filed_on: date | None = None) -> list[ShippingBillRef]:
        del number, filed_on
        return []

    async def for_shipment(self, shipment_id: uuid.UUID) -> list[ShippingBillRef]:
        del shipment_id
        return []

    async def status(self, declaration_id: uuid.UUID) -> str | None:
        del declaration_id
        return None


CANCELLED = "cancelled"
