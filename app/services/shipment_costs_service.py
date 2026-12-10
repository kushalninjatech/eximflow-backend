"""What a shipment cost (SHP-03i, CST-01; ADR 0371): per cost category, what the quotation's cost
sheet costed it at and what bills actually charged it, each converted to the workspace's base
currency. Read only: no table, no cache. Money is exact `Decimal`; each amount is converted once
(ADR 0023) with the newest recorded rate within 30 days of its date (ADR 0132, `fx_convert`), and
an amount without a rate is listed but left out of the totals, never guessed."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext
from typing import Any, Final

from app.core import clock, copy
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource, field_visible
from app.core.exceptions import NotFoundError
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.repositories.shipment_costs import (
    BilledGoods,
    BilledService,
    OrderLineFacts,
    RateRow,
    SheetFacts,
    ShipmentCostsRepository,
    ShippedQty,
)
from app.schemas.shipment_costs import (
    ShipmentCostCategory,
    ShipmentCostItemRead,
    ShipmentCostsRead,
    ShipmentCostTotals,
)
from app.schemas.shipment_execution import MoneyAmount
from app.services.fx_convert import Converter
from app.services.payments.matching import FxRate
from app.services.pricing import round_money
from app.validators.iso import minor_units

ZERO = Decimal(0)
ONE = Decimal(1)
_PRECISION = 60

# The categories, in the order the Money tab lists them.
CATEGORIES: Final[tuple[ShipmentCostCategory, ...]] = (
    "product_cost",
    "freight",
    "customs_broker",
    "transport",
    "inspection",
    "bank_charges",
    "insurance",
    "port",
    "other",
)

# Cost-sheet component code -> category (ADR 0371 §2). Anything not listed is `other`.
COMPONENT_CATEGORY: Final[dict[str, ShipmentCostCategory]] = {
    "goods": "product_cost",
    "packing": "product_cost",
    "inland_origin": "transport",
    "export_clearance": "customs_broker",
    "origin_terminal": "port",
    "main_freight": "freight",
    "insurance": "insurance",
    "destination_terminal": "port",
    "inland_destination": "port",
    "unloading": "port",
    "import_clearance": "customs_broker",
    "duties_taxes": "other",
    "finance": "other",
    "commission": "other",
    "bank_charges": "bank_charges",
    "other": "other",
}


def component_category(code: str) -> ShipmentCostCategory:
    return COMPONENT_CATEGORY.get(code, "other")


def bill_category(cost_category: str) -> ShipmentCostCategory:
    """A service line's category; a category the Money tab doesn't list (job work's processing
    charge) is `other`."""
    return cost_category if cost_category in CATEGORIES else "other"


def apportion[K: Hashable](
    total: Decimal, weights: Mapping[K, Decimal], currency: str
) -> dict[K, Decimal]:
    """Split `total` between the keys of `weights` in proportion to them, in `currency`'s minor
    units, so the parts add up to the total exactly: each part is rounded down and the units left
    over go to the largest remainders (ties to the smaller key). Zero or negative weights get
    nothing; no weights, no split."""
    digits = minor_units(currency)
    quantum = Decimal(1).scaleb(-(2 if digits is None else digits))
    positive = {k: w for k, w in weights.items() if w > 0}
    if not positive:
        return {}
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        total = total.quantize(quantum)
        whole = sum(positive.values(), ZERO)
        floors: dict[K, Decimal] = {}
        remainders: dict[K, Decimal] = {}
        for key, weight in positive.items():
            exact = total * weight / whole
            floors[key] = exact.quantize(quantum, rounding=ROUND_DOWN)
            remainders[key] = exact - floors[key]
        left = round((total - sum(floors.values(), ZERO)) / quantum)
        for key in sorted(remainders, key=lambda k: (-remainders[k], str(k)))[:left]:
            floors[key] += quantum
    return floors


def money_str(rate: Decimal) -> str:
    return format(rate.normalize(), "f")


@dataclass
class _Row:
    """An item being assembled; costed and actual are in `currency`."""

    id: str
    category: ShipmentCostCategory
    description: str
    currency: str
    on: date
    costed: Decimal | None = None
    actual: Decimal | None = None
    party_name: str | None = None
    source_ref: str | None = None
    vendor_bill_id: uuid.UUID | None = None


class ShipmentCostsService:
    def __init__(
        self, tenant_id: uuid.UUID, repo: ShipmentCostsRepository, policy: AccessPolicy
    ) -> None:
        self._tenant_id = tenant_id
        self._repo = repo
        self._policy = policy

    async def get(self, shipment_id: uuid.UUID) -> ShipmentCostsRead:
        shipment = await self._repo.shipment(shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        base = await self._repo.base_currency(self._tenant_id)
        assert base is not None
        # Visibility last in effect, first in cost: a caller who can't see costs costs us nothing.
        if not field_visible(self._policy, FieldClass.COST, SensitiveResource.VENDOR_BILL):
            return self._hidden(shipment_id, base)
        show_party = field_visible(self._policy, FieldClass.SUPPLIER, SensitiveResource.VENDOR_BILL)
        today = clock.now().date()
        order_id = shipment.sales_order_id

        order_lines: list[OrderLineFacts] = []
        shipped: list[ShippedQty] = []
        live: list[uuid.UUID] = []
        sheet: SheetFacts | None = None
        goods: list[BilledGoods] = []
        if order_id is not None:
            order_lines = await self._repo.order_lines(order_id)
            shipped = await self._repo.shipped(order_id)
            live = await self._repo.live_shipments(order_id)
            sheet = await self._repo.cost_sheet(order_id)
            goods = await self._repo.billed_goods([ln.id for ln in order_lines])
        services = await self._repo.billed_services(shipment.id, order_id)

        by_line: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = defaultdict(dict)
        by_order: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
        for s in shipped:
            by_line[s.sales_order_line_id][s.shipment_id] = (
                by_line[s.sales_order_line_id].get(s.shipment_id, ZERO) + s.quantity
            )
            by_order[s.shipment_id] += s.quantity
        if not any(w > 0 for w in by_order.values()):
            # Nothing is linked to order lines: the live shipments share an order-level cost
            # equally.
            by_order = defaultdict(lambda: ZERO, {sid: ONE for sid in live})

        rows = self._actual_rows(shipment.id, services, goods, by_order, by_line, show_party)
        costed = self._costed(sheet, order_lines, by_line, shipment.id)

        currencies = {base, *(r.currency for r in rows)}
        if costed is not None and sheet is not None:
            currencies.add(sheet.currency)
        if shipment.value_currency:
            currencies.add(shipment.value_currency)
        dates = [r.on for r in rows] + [today]
        rates = await self._repo.rates(
            currencies,
            start=min(dates) - timedelta(days=FX_MAX_AGE_DAYS),
            end=max(dates),
        )
        converters = _Converters(rates, base)

        items = self._merge(rows, costed, sheet, today)
        return self._read(shipment.id, shipment.value_currency, base, items, converters, today)

    # ------------------------------------------------------------ actual

    def _actual_rows(
        self,
        shipment_id: uuid.UUID,
        services: Sequence[BilledService],
        goods: Sequence[BilledGoods],
        by_order: Mapping[uuid.UUID, Decimal],
        by_line: Mapping[uuid.UUID, Mapping[uuid.UUID, Decimal]],
        show_party: bool,
    ) -> list[_Row]:
        rows: dict[uuid.UUID, _Row] = {}
        for b in services:
            if b.to_order:
                amount = apportion(b.amount, by_order, b.currency).get(shipment_id, ZERO)
            else:
                amount = b.amount
            if amount <= 0:
                continue
            row = rows.get(b.line_id)
            if row is None:
                row = rows[b.line_id] = _Row(
                    id=str(b.line_id),
                    category=bill_category(b.cost_category),
                    description=b.description,
                    currency=b.currency,
                    on=b.bill_date,
                    actual=ZERO,
                    party_name=b.supplier if show_party else None,
                    source_ref=b.bill_ref,
                    vendor_bill_id=b.bill_id,
                )
            assert row.actual is not None
            row.actual += amount
        for g in goods:
            amount = apportion(g.amount, by_line.get(g.sales_order_line_id, {}), g.currency).get(
                shipment_id, ZERO
            )
            if amount <= 0:
                continue
            rows[g.line_id] = _Row(
                id=str(g.line_id),
                category="product_cost",
                description=copy.SHIPMENT_COSTS["goods"].format(po_ref=g.po_ref),
                currency=g.currency,
                on=g.bill_date,
                actual=amount,
                party_name=g.supplier if show_party else None,
                source_ref=g.bill_ref,
                vendor_bill_id=g.bill_id,
            )
        return sorted(rows.values(), key=lambda r: (r.on, r.source_ref or "", r.id))

    # ------------------------------------------------------------ costed

    @staticmethod
    def _costed(
        sheet: SheetFacts | None,
        order_lines: Sequence[OrderLineFacts],
        by_line: Mapping[uuid.UUID, Mapping[uuid.UUID, Decimal]],
        shipment_id: uuid.UUID,
    ) -> dict[ShipmentCostCategory, Decimal] | None:
        """The sheet's components of the quotation's own incoterm, per category, scaled to this
        shipment (ADR 0371 §2). None without a sheet, or when the shipment carries nothing of
        the order that could be scaled."""
        if sheet is None:
            return None
        ladder: list[dict[str, Any]] = sheet.result.get("ladder") or []
        term = next((t for t in ladder if t.get("selected")), None)
        if term is None:
            return None
        ratio = shipped_ratio(order_lines, by_line, shipment_id)
        if ratio is None:
            return None
        sums: dict[ShipmentCostCategory, Decimal] = {}
        for c in term.get("components") or []:
            category = component_category(str(c.get("code")))
            sums[category] = sums.get(category, ZERO) + Decimal(str(c.get("amount") or 0))
        with localcontext() as ctx:
            ctx.prec = _PRECISION
            return {k: round_money(v * ratio, sheet.currency) for k, v in sums.items()}

    # ------------------------------------------------------------ assembly

    @staticmethod
    def _merge(
        rows: list[_Row],
        costed: dict[ShipmentCostCategory, Decimal] | None,
        sheet: SheetFacts | None,
        today: date,
    ) -> list[_Row]:
        """Items in category order. A category's costed amount rides on its first billed row when
        that bill is in the sheet's currency (one row to compare); otherwise it is a row of its
        own, `id` the category."""
        items: list[_Row] = []
        for category in CATEGORIES:
            billed = [r for r in rows if r.category == category]
            amount = None if costed is None else costed.get(category)
            if amount is not None:
                assert sheet is not None
                head = billed[0] if billed else None
                if head is not None and head.currency == sheet.currency:
                    head.costed = amount
                else:
                    items.append(
                        _Row(
                            id=category,
                            category=category,
                            description=copy.SHIPMENT_COST_LABELS[category],
                            currency=sheet.currency,
                            on=today,
                            costed=amount,
                            source_ref=sheet.quotation_ref,
                        )
                    )
            items.extend(billed)
        return items

    def _read(
        self,
        shipment_id: uuid.UUID,
        value_currency: str | None,
        base: str,
        items: list[_Row],
        converters: _Converters,
        today: date,
    ) -> ShipmentCostsRead:
        out: list[ShipmentCostItemRead] = []
        costed_total: Decimal | None = None
        actual_total: Decimal | None = None
        unconverted = False
        for r in items:
            conv = converters.at(r.on)
            one = conv.convert(ONE, r.currency)
            if one is None:
                unconverted = True
            else:
                if r.costed is not None:
                    c = conv.convert(r.costed, r.currency)
                    assert c is not None
                    costed_total = (costed_total or ZERO) + c.amount
                if r.actual is not None:
                    a = conv.convert(r.actual, r.currency)
                    assert a is not None
                    actual_total = (actual_total or ZERO) + a.amount
            out.append(
                ShipmentCostItemRead(
                    id=r.id,
                    category=r.category,
                    category_label=copy.SHIPMENT_COST_LABELS[r.category],
                    description=r.description,
                    costed=None
                    if r.costed is None
                    else MoneyAmount(currency=r.currency, amount=r.costed),
                    actual=None
                    if r.actual is None
                    else MoneyAmount(currency=r.currency, amount=r.actual),
                    fx_rate=None if one is None else money_str(one.rate),
                    party_name=r.party_name,
                    source_ref=r.source_ref,
                    vendor_bill_id=r.vendor_bill_id,
                )
            )
        value_rate = None
        if value_currency:
            found = converters.at(today).convert(ONE, value_currency)
            value_rate = None if found is None else money_str(found.rate)
        return ShipmentCostsRead(
            shipment_id=shipment_id,
            visible=True,
            base_currency=base,
            value_fx_rate=value_rate,
            unconverted=unconverted,
            items=out,
            totals=ShipmentCostTotals(costed_base=costed_total, actual_base=actual_total),
        )

    @staticmethod
    def _hidden(shipment_id: uuid.UUID, base: str) -> ShipmentCostsRead:
        """Without cost visibility (ADR 0025, 0145): the categories, no amount, party or bill."""
        return ShipmentCostsRead(
            shipment_id=shipment_id,
            visible=False,
            base_currency=base,
            value_fx_rate=None,
            unconverted=False,
            items=[
                ShipmentCostItemRead(
                    id=c,
                    category=c,
                    category_label=copy.SHIPMENT_COST_LABELS[c],
                    description=copy.SHIPMENT_COST_LABELS[c],
                    costed=None,
                    actual=None,
                    fx_rate=None,
                    party_name=None,
                    source_ref=None,
                    vendor_bill_id=None,
                )
                for c in CATEGORIES
            ],
            totals=ShipmentCostTotals(costed_base=None, actual_base=None),
        )


class _Converters:
    """One `Converter` per date, over the rates fetched once."""

    def __init__(self, rates: Sequence[RateRow], base: str) -> None:
        self._rates = [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rates]
        self._base = base
        self._by_date: dict[date, Converter] = {}

    def at(self, on: date) -> Converter:
        found = self._by_date.get(on)
        if found is None:
            found = self._by_date[on] = Converter(self._rates, self._base, on)
        return found


def shipped_ratio(
    order_lines: Sequence[OrderLineFacts],
    by_line: Mapping[uuid.UUID, Mapping[uuid.UUID, Decimal]],
    shipment_id: uuid.UUID,
) -> Decimal | None:
    """This shipment's share of the order: per order line, shipped / ordered quantity, weighted by
    the line's value (its quantity when no line is priced). None when it carries none of it."""
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        priced = sum((ln.weight for ln in order_lines), ZERO) > 0
        num = ZERO
        den = ZERO
        for ln in order_lines:
            if ln.quantity <= 0:
                continue
            weight = ln.weight if priced else ONE
            den += weight
            num += weight * by_line.get(ln.id, {}).get(shipment_id, ZERO) / ln.quantity
        if den == 0 or num == 0:
            return None
        return num / den
