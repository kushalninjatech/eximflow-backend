"""`ShippingBillDirectory` over the customs module's declarations (ADR 0104 §3, ADR 0098).

Reads go through `CustomsDeclarationService` so the pack facts (India: RoDTEP / drawback claimed,
EGM filed) are computed exactly as the declarations register shows them. Only live export
declarations count: drafts have no number yet and cancelled ones prove nothing.
"""

from __future__ import annotations

import uuid
from datetime import date

from app.core.constants import TradeDirection
from app.core.customs_constants import LIVE_DECLARATION_STATUSES
from app.core.exceptions import NotFoundError
from app.repositories.payments import ShippingBillLookupRepository
from app.schemas.customs import DeclarationRead
from app.services.customs_declaration_service import CustomsDeclarationService
from app.services.payments.shipping_bills import ShippingBillRef


def _gstin(value: object) -> str | None:
    return (value.strip().upper() or None) if isinstance(value, str) else None


def _ref(d: DeclarationRead) -> ShippingBillRef | None:
    if d.trade_direction is not TradeDirection.EXPORT or d.status not in LIVE_DECLARATION_STATUSES:
        return None
    if d.number is None:
        return None
    return ShippingBillRef(
        id=d.id,
        number=d.number,
        filed_on=d.declaration_date,
        port_code=d.customs_office,
        shipment_id=d.shipment_id,
        status=d.status.value,
        value_basis=d.value_basis,
        currency=d.currency,
        value=d.value,
        base_currency=d.base_currency,
        base_value=d.base_value,
        cleared_on=d.cleared_on,
        exited_on=d.exited_on,
        facts=dict(d.facts),
        gstin=_gstin(d.data.get("gstin")),
    )


class CustomsShippingBills:
    def __init__(
        self, declarations: CustomsDeclarationService, lookup: ShippingBillLookupRepository
    ) -> None:
        self._declarations = declarations
        self._lookup = lookup

    async def _read(self, declaration_id: uuid.UUID) -> DeclarationRead | None:
        await self._lookup.reload_expired(declaration_id)
        try:
            return await self._declarations.get(declaration_id)
        except NotFoundError:
            return None

    async def get(self, declaration_id: uuid.UUID) -> ShippingBillRef | None:
        found = await self._read(declaration_id)
        return _ref(found) if found is not None else None

    async def status(self, declaration_id: uuid.UUID) -> str | None:
        found = await self._read(declaration_id)
        return found.status.value if found is not None else None

    async def find(self, number: str, filed_on: date | None = None) -> list[ShippingBillRef]:
        out = []
        for declaration_id in await self._lookup.ids_by_number(number, filed_on):
            found = await self.get(declaration_id)
            if found is not None:
                out.append(found)
        return out

    async def for_shipment(self, shipment_id: uuid.UUID) -> list[ShippingBillRef]:
        out = []
        for declaration_id in await self._lookup.ids_for_shipment(shipment_id):
            found = await self.get(declaration_id)
            if found is not None:
                out.append(found)
        return out
