"""One invoice, one number (ReceivablesService.next_ref, hermetic): a commercial invoice for a
shipment whose commercial invoice document was drawn up carries the number printed on it, unless
another invoice already used that number; otherwise the series numbers it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, cast

import pytest

from app.core.constants import ActorType
from app.core.payment_constants import InvoiceKind
from app.core.tenancy import TenantContext
from app.models.orders import SalesOrder
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.services.numbering_service import NumberingService
from app.services.receivables_service import PRINTED_INVOICE, ReceivablesService

SHIPMENT = uuid.uuid4()


@dataclass
class Invoices:
    printed: dict[uuid.UUID, str] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    asked: list[tuple[uuid.UUID, str]] = field(default_factory=list)

    async def printed_number(self, shipment_id: uuid.UUID, type_code: str) -> str | None:
        self.asked.append((shipment_id, type_code))
        return self.printed.get(shipment_id)

    async def ref_in_use(self, ref: str, *, exclude: uuid.UUID | None = None) -> bool:
        return ref in self.used

    async def invoiced_total(self, *_: Any, **__: Any) -> Decimal:
        return Decimal(0)


@dataclass
class Series:
    taken: list[str] = field(default_factory=list)

    async def next(self, key: str, *, entity_id: uuid.UUID | None = None) -> str:
        number = f"{key.upper()}/{len(self.taken) + 1:04d}"
        self.taken.append(number)
        return number


@dataclass
class Repos:
    invoices: Invoices


def service(invoices: Invoices, series: Series) -> ReceivablesService:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    return ReceivablesService(
        ctx,
        cast(PaymentRepositories, Repos(invoices)),
        cast(PaymentLookups, object()),
        cast(NumberingService, series),
        amounts_visible=True,
    )


def order(pi_number: str | None = None) -> SalesOrder:
    return SalesOrder(id=uuid.uuid4(), pi_number=pi_number)


async def test_a_commercial_invoice_takes_the_number_printed_on_the_shipments_ci() -> None:
    invoices, series = Invoices(printed={SHIPMENT: "INV/26-27/0007"}), Series()
    ref = await service(invoices, series).next_ref(
        InvoiceKind.COMMERCIAL, order(), shipment=SHIPMENT
    )
    assert ref == "INV/26-27/0007"
    assert series.taken == []
    assert invoices.asked == [(SHIPMENT, PRINTED_INVOICE)]


async def test_a_printed_number_another_invoice_used_is_not_reused() -> None:
    invoices = Invoices(printed={SHIPMENT: "INV/26-27/0007"}, used={"INV/26-27/0007"})
    series = Series()
    ref = await service(invoices, series).next_ref(
        InvoiceKind.COMMERCIAL, order(), shipment=SHIPMENT
    )
    assert ref == "INVOICE/0001"


@pytest.mark.parametrize("shipment", [None, uuid.uuid4()])
async def test_without_a_printed_ci_the_series_numbers_it(shipment: uuid.UUID | None) -> None:
    invoices, series = Invoices(printed={SHIPMENT: "INV/26-27/0007"}), Series()
    ref = await service(invoices, series).next_ref(
        InvoiceKind.COMMERCIAL, order(), shipment=shipment
    )
    assert ref == "INVOICE/0001"


async def test_a_proforma_keeps_the_pi_number_and_never_reads_the_ci() -> None:
    invoices, series = Invoices(printed={SHIPMENT: "INV/26-27/0007"}), Series()
    ref = await service(invoices, series).next_ref(
        InvoiceKind.PROFORMA, order(pi_number="PI/26-27/003"), shipment=SHIPMENT
    )
    assert ref == "PI/26-27/003"
    assert invoices.asked == []
