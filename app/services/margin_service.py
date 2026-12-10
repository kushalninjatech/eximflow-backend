"""Profit of a shipment and of a sales order (MRG-01, SHP-03i, SO-02f; ADR 0371 "Profit"): revenue,
each cost category, bank charges, realised FX and export incentives, costed against actual, in the
workspace's base currency. Read only: no table, no cache.

Costs come from the shipment-costs service; this adds revenue (invoices less credit notes plus debit
notes), the receipts' bank charges, the realised FX of the receipts and the incentives. Every amount
is converted once and rounded once (ADR 0023) with the newest recorded rate within 30 days (ADR
0132); an amount without a rate is left out of the totals and flagged, never guessed.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final

from app.core import clock, copy
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource, field_visible
from app.core.constants import TradeDirection
from app.core.exceptions import NotFoundError
from app.core.payment_constants import IncentiveStatus
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.core.shipment_constants import MoneyState, Track
from app.core.shipment_status import is_complete
from app.repositories.margin import (
    ClaimFacts,
    InvoiceFacts,
    MarginRepository,
    OrderFacts,
    ReceiptShare,
    ShipmentFacts,
    ShippedPrice,
)
from app.repositories.money import FxFilters, RealisedFxRepository
from app.repositories.shipment_costs import (
    OrderLineFacts,
    RateRow,
    SheetFacts,
    ShipmentCostsRepository,
)
from app.schemas.margin import MarginLineKey, MarginLineRead, MarginRead
from app.schemas.shipment_costs import ShipmentCostsRead
from app.services.fx_convert import Converter
from app.services.payments.matching import FxRate
from app.services.pricing import round_money
from app.services.realised_fx_service import MAX_LINES, RealisedFxCalculator
from app.services.shipment_costs_service import (
    ShipmentCostsService,
    apportion,
    shipped_ratio,
)

ZERO = Decimal(0)
HUNDRED = Decimal(100)
_PCT = Decimal("0.01")
_NIL = uuid.UUID(int=0)

LINE_KEYS: Final[tuple[MarginLineKey, ...]] = (
    "revenue",
    "product_cost",
    "freight",
    "customs_broker",
    "inland",
    "insurance",
    "inspection",
    "bank_charges",
    "fx",
    "incentives",
    "other",
)
# Income lines add to the margin, cost lines subtract; `fx` is signed (a loss is negative).
_COST_KEYS: Final[tuple[MarginLineKey, ...]] = (
    "product_cost",
    "freight",
    "customs_broker",
    "inland",
    "insurance",
    "inspection",
    "bank_charges",
    "other",
)
# Shipment-cost category -> margin line (ADR 0371 "Profit"): transport is `inland`, port is `other`.
LINE_OF_CATEGORY: Final[dict[str, MarginLineKey]] = {
    "product_cost": "product_cost",
    "freight": "freight",
    "customs_broker": "customs_broker",
    "transport": "inland",
    "insurance": "insurance",
    "inspection": "inspection",
    "bank_charges": "bank_charges",
    "port": "other",
    "other": "other",
}
# Incentive claims whose money or credit has been received; claimed or sanctioned ones are open.
_CREDITED = frozenset({IncentiveStatus.RECEIVED.value})
_AWAITED = frozenset({IncentiveStatus.CLAIMED.value, IncentiveStatus.SANCTIONED.value})


@dataclass
class Parts:
    """Amounts per line in the base currency; a line without an amount is absent (null)."""

    costed: dict[MarginLineKey, Decimal] = field(default_factory=dict)
    actual: dict[MarginLineKey, Decimal] = field(default_factory=dict)
    reasons: set[str] = field(default_factory=set)
    unconverted: bool = False

    def put(self, side: str, key: MarginLineKey, amount: Decimal) -> None:
        target = self.costed if side == "costed" else self.actual
        target[key] = target.get(key, ZERO) + amount

    def absorb(self, other: Parts) -> None:
        for key, v in other.costed.items():
            self.put("costed", key, v)
        for key, v in other.actual.items():
            self.put("actual", key, v)
        self.reasons |= other.reasons
        self.unconverted = self.unconverted or other.unconverted


def margin_of(side: Mapping[MarginLineKey, Decimal]) -> Decimal | None:
    """Income less costs of one column; null without revenue (a margin needs a price)."""
    revenue = side.get("revenue")
    if revenue is None:
        return None
    total = revenue + side.get("incentives", ZERO) + side.get("fx", ZERO)
    for key in _COST_KEYS:
        total -= side.get(key, ZERO)
    return total


def margin_pct(margin: Decimal | None, revenue: Decimal | None) -> Decimal | None:
    """Margin over revenue, in percent to 2 decimals half up; null without revenue."""
    if margin is None or revenue is None or revenue == 0:
        return None
    return (margin * HUNDRED / revenue).quantize(_PCT, rounding=ROUND_HALF_UP)


def receipt_charges(
    shares: Iterable[ReceiptShare], invoice_ids: set[uuid.UUID]
) -> dict[tuple[uuid.UUID, str, date], Decimal]:
    """The part of each receipt's bank charges that falls on `invoice_ids`: the charges are split
    between all the receipt's live allocations in proportion to their amounts, in the receipt
    currency's minor units, by largest remainder, so the parts of one receipt add up to its
    charges exactly (ADR 0371 "Profit"). Keyed by (receipt, its currency, its value date)."""
    by_payment: dict[uuid.UUID, list[ReceiptShare]] = defaultdict(list)
    for s in shares:
        by_payment[s.payment_id].append(s)
    out: dict[tuple[uuid.UUID, str, date], Decimal] = {}
    for payment_id, rows in by_payment.items():
        first = rows[0]
        parts = apportion(
            first.bank_charges, {r.allocation_id: r.amount for r in rows}, first.currency
        )
        ours = sum(
            (parts.get(r.allocation_id, ZERO) for r in rows if r.invoice_id in invoice_ids), ZERO
        )
        if ours > 0:
            out[(payment_id, first.currency, first.value_date)] = ours
    return out


@dataclass
class _OrderContext:
    """The order-level facts shared by the shipments of one order, read once."""

    facts: OrderFacts | None
    sheet: SheetFacts | None
    by_line: dict[uuid.UUID, dict[uuid.UUID, Decimal]]
    lines: list[OrderLineFacts]


@dataclass
class _Loaded:
    """One shipment's own facts."""

    facts: ShipmentFacts
    costs: ShipmentCostsRead
    invoices: list[InvoiceFacts]
    shares: list[ReceiptShare]
    claims: list[ClaimFacts]
    prices: list[ShippedPrice]


@dataclass
class _Unshipped:
    invoices: list[InvoiceFacts]
    shares: list[ReceiptShare]
    bills: list[Any]
    goods: list[Any]


class _Money:
    """Converts to base with the rates fetched once."""

    def __init__(self, rates: Sequence[RateRow], base: str) -> None:
        self.base = base
        self._rates = [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rates]
        self._at: dict[date, Converter] = {}

    def to_base(self, amount: Decimal, currency: str, on: date) -> Decimal | None:
        conv = self._at.get(on)
        if conv is None:
            conv = self._at[on] = Converter(self._rates, self.base, on)
        found = conv.convert(amount, currency)
        return None if found is None else found.amount


class MarginService:
    def __init__(
        self,
        tenant_id: uuid.UUID,
        repo: MarginRepository,
        costs: ShipmentCostsService,
        costs_repo: ShipmentCostsRepository,
        fx: RealisedFxCalculator,
        fx_repo: RealisedFxRepository,
        policy: AccessPolicy,
    ) -> None:
        self._tenant_id = tenant_id
        self._repo = repo
        self._costs = costs
        self._costs_repo = costs_repo
        self._fx = fx
        self._fx_repo = fx_repo
        self._policy = policy

    # ------------------------------------------------------------ entry points

    async def shipment(self, shipment_id: uuid.UUID) -> MarginRead:
        facts = await self._repo.shipment(shipment_id)
        if facts is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        base = await self._base()
        if not self._visible():
            return self._hidden("shipment", shipment_id, shipment_id, base)
        order = await self._order_context(facts.sales_order_id)
        loaded = await self._load(facts)
        if loaded is None:
            return self._hidden("shipment", shipment_id, shipment_id, base)
        money = await self._money(base, [loaded], order)
        parts = await self._compute(loaded, order, money, base)
        return self._read("shipment", shipment_id, shipment_id, base, parts)

    async def sales_order(self, order_id: uuid.UUID) -> MarginRead:
        order_facts = await self._repo.order(order_id)
        if order_facts is None:
            raise NotFoundError(copy.ORDERS["sales_order_not_found"])
        base = await self._base()
        # Amounts need margin visibility and the costs behind it; checked before any amount is
        # read, whether or not the order has shipments.
        if not self._visible() or not field_visible(
            self._policy, FieldClass.COST, SensitiveResource.VENDOR_BILL
        ):
            return self._hidden("sales_order", order_id, None, base)
        # The order-level facts are read once and shared by every shipment's computation.
        order = await self._order_context(order_id, order_facts)
        loaded: list[_Loaded] = []
        for facts in await self._repo.live_shipment_facts(order_id):
            one = await self._load(facts)
            if one is None:
                return self._hidden("sales_order", order_id, None, base)
            loaded.append(one)
        unshipped = await self._load_unshipped(order_id)
        money = await self._money(base, loaded, order, unshipped)
        total = Parts()
        for one in loaded:
            total.absorb(await self._compute(one, order, money, base))
        total.absorb(self._compute_unshipped(unshipped, money, base))
        return self._read("sales_order", order_id, None, base, total)

    # ------------------------------------------------------------ parts

    def _visible(self) -> bool:
        return field_visible(self._policy, FieldClass.MARGIN, SensitiveResource.SALES_ORDER)

    async def _base(self) -> str:
        base = await self._costs_repo.base_currency(self._tenant_id)
        if base is None:
            raise RuntimeError(f"workspace {self._tenant_id} has no base currency")
        return base

    async def _order_context(
        self, order_id: uuid.UUID | None, facts: OrderFacts | None = None
    ) -> _OrderContext:
        """What the order's shipments share: the order, its cost sheet, its lines and what every
        live shipment carries of them."""
        if order_id is None:
            return _OrderContext(None, None, {}, [])
        order = facts or await self._repo.order(order_id)
        sheet = await self._costs_repo.cost_sheet(order_id)
        lines = await self._costs_repo.order_lines(order_id)
        by_line: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = defaultdict(dict)
        for s in await self._costs_repo.shipped(order_id):
            held = by_line[s.sales_order_line_id]
            held[s.shipment_id] = held.get(s.shipment_id, ZERO) + s.quantity
        return _OrderContext(order, sheet, by_line, lines)

    async def _money(
        self,
        base: str,
        loaded: Sequence[_Loaded],
        order: _OrderContext,
        unshipped: _Unshipped | None = None,
    ) -> _Money:
        """The rates every amount needs, in one query."""
        today = clock.now().date()
        currencies: set[str] = set()
        dates = [today]
        if order.facts is not None:
            currencies.add(order.facts.currency)
        if order.sheet is not None:
            currencies.add(order.sheet.currency)
        for one in loaded:
            currencies |= {i.currency for i in one.invoices}
            currencies |= {s.currency for s in one.shares}
            currencies |= {c.currency for c in one.claims if c.currency}
            dates += [i.issue_date for i in one.invoices]
            dates += [s.value_date for s in one.shares]
        if unshipped is not None:
            billed = (*unshipped.bills, *unshipped.goods)
            currencies |= {i.currency for i in unshipped.invoices}
            currencies |= {s.currency for s in unshipped.shares}
            currencies |= {b.currency for b in billed}
            dates += [i.issue_date for i in unshipped.invoices]
            dates += [s.value_date for s in unshipped.shares]
            dates += [b.bill_date for b in billed]
        rates = await self._costs_repo.rates(
            {base, *currencies},
            start=min(dates) - timedelta(days=FX_MAX_AGE_DAYS),
            end=max(dates),
        )
        return _Money(rates, base)

    async def _load(self, facts: ShipmentFacts) -> _Loaded | None:
        """The shipment's own facts; None when the caller may not see the costs behind the
        margin."""
        costs = await self._costs.get(facts.id)
        if not costs.visible:
            return None
        invoices = await self._repo.invoices(shipment_id=facts.id)
        return _Loaded(
            facts=facts,
            costs=costs,
            invoices=invoices,
            shares=await self._repo.receipt_shares([i.id for i in invoices]),
            claims=await self._repo.claims(facts.id),
            prices=await self._repo.shipped_prices(facts.id),
        )

    async def _compute(
        self, loaded: _Loaded, order: _OrderContext, money: _Money, base: str
    ) -> Parts:
        facts, costs = loaded.facts, loaded.costs
        invoices, shares, claims, prices = (
            loaded.invoices,
            loaded.shares,
            loaded.claims,
            loaded.prices,
        )
        today = clock.now().date()
        sheet = order.sheet
        ratio = None
        if facts.sales_order_id is not None:
            ratio = shipped_ratio(order.lines, order.by_line, facts.id)
        parts = Parts(unconverted=costs.unconverted)
        # Costs: the shipment-costs read, converted with the rate it already names.
        for item in costs.items:
            key = LINE_OF_CATEGORY[item.category]
            rate = None if item.fx_rate is None else Decimal(item.fx_rate)
            for side, amount in (("costed", item.costed), ("actual", item.actual)):
                if amount is None:
                    continue
                if rate is None:
                    parts.unconverted = True
                else:
                    parts.put(side, key, round_money(amount.amount * rate, base))

        self._revenue(parts, invoices, money, base)
        self._bank_charges(parts, shares, {i.id for i in invoices}, money)
        await self._realised_fx(parts, facts.id, base)
        self._incentives(parts, claims, sheet, ratio, money, today)
        order_facts = order.facts
        if order_facts is not None:
            exact = [
                round_money(p.line_total * p.shipped / p.ordered, order_facts.currency)
                for p in prices
                if p.line_total is not None and p.ordered > 0
            ]
            if exact:
                converted = money.to_base(sum(exact, ZERO), order_facts.currency, today)
                if converted is None:
                    parts.unconverted = True
                else:
                    parts.put("costed", "revenue", converted)

        is_money_done = is_complete(
            Track.MONEY,
            MoneyState(facts.money_state),
            trade_direction=TradeDirection(facts.trade_direction),
            realisation_required=facts.realisation_required,
        )
        if not is_money_done:
            parts.reasons.add("money_track_open")
        if any(i.outstanding > 0 for i in invoices):
            parts.reasons.add("invoice_unpaid")
        if any(c.status in _AWAITED for c in claims):
            parts.reasons.add("incentive_not_credited")
        if any(k in _COST_KEYS and k not in parts.actual for k in parts.costed):
            parts.reasons.add("actual_missing")
        return parts

    def _revenue(
        self, parts: Parts, invoices: Sequence[InvoiceFacts], money: _Money, base: str
    ) -> None:
        """Finalized commercial invoices less credit notes plus debit notes, at the rate each was
        booked at (ADR 0123) so the realised FX line is the only FX effect, else the newest rate."""
        for inv in invoices:
            net = inv.total - inv.credited + inv.debited
            if inv.currency != base and inv.booked_rate is not None and inv.booked_base == base:
                converted: Decimal | None = round_money(net * inv.booked_rate, base)
            else:
                converted = money.to_base(net, inv.currency, inv.issue_date)
            if converted is None:
                parts.unconverted = True
            else:
                parts.put("actual", "revenue", converted)

    def _bank_charges(
        self,
        parts: Parts,
        shares: Sequence[ReceiptShare],
        invoice_ids: set[uuid.UUID],
        money: _Money,
    ) -> None:
        for (_, currency, on), amount in receipt_charges(shares, invoice_ids).items():
            converted = money.to_base(amount, currency, on)
            if converted is None:
                parts.unconverted = True
            else:
                parts.put("actual", "bank_charges", converted)

    async def _realised_fx(self, parts: Parts, shipment_id: uuid.UUID, base: str) -> None:
        """The realised gain or loss of the allocations to the shipment's invoices: the same
        figures as the realised-FX report grouped by shipment (ADR 0123)."""
        rows = await self._fx_repo.rows(FxFilters(shipment_id=shipment_id), limit=MAX_LINES)
        computed = await self._fx.compute(rows, base)
        gains = [r.gain for r in computed.results if r.gain is not None]
        if any(r.gain is None for r in computed.results):
            parts.unconverted = True
        if gains:
            parts.put("actual", "fx", sum(gains, ZERO))

    def _incentives(
        self,
        parts: Parts,
        claims: Sequence[ClaimFacts],
        sheet: Any,
        ratio: Decimal | None,
        money: _Money,
        today: date,
    ) -> None:
        if sheet is not None and ratio is not None:
            ladder: list[dict[str, Any]] = sheet.result.get("ladder") or []
            term = next((t for t in ladder if t.get("selected")), None)
            total = Decimal(str((term or {}).get("incentives_total") or 0))
            amount = round_money(total * ratio, sheet.currency)
            if amount > 0:
                converted = money.to_base(amount, sheet.currency, today)
                if converted is None:
                    parts.unconverted = True
                else:
                    parts.put("costed", "incentives", converted)
        for c in claims:
            if c.status not in _CREDITED or c.received_amount is None or c.currency is None:
                continue
            converted = money.to_base(c.received_amount, c.currency, today)
            if converted is None:
                parts.unconverted = True
            else:
                parts.put("actual", "incentives", converted)

    async def _load_unshipped(self, order_id: uuid.UUID) -> _Unshipped:
        """What the order holds that no shipment carries: invoices of the order alone, and, when
        nothing is shipped, the bills allocated to the order itself (actual only)."""
        invoices = await self._repo.invoices(unshipped_of_order=order_id)
        bills: list[Any] = []
        goods: list[Any] = []
        if not await self._repo.has_live_shipments(order_id):
            bills = list(await self._costs_repo.billed_services(_NIL, order_id))
            lines = await self._costs_repo.order_lines(order_id)
            goods = list(await self._costs_repo.billed_goods([ln.id for ln in lines]))
        return _Unshipped(
            invoices, await self._repo.receipt_shares([i.id for i in invoices]), bills, goods
        )

    def _compute_unshipped(self, unshipped: _Unshipped, money: _Money, base: str) -> Parts:
        parts = Parts()
        self._revenue(parts, unshipped.invoices, money, base)
        self._bank_charges(parts, unshipped.shares, {i.id for i in unshipped.invoices}, money)
        if any(i.outstanding > 0 for i in unshipped.invoices):
            parts.reasons.add("invoice_unpaid")
        for b in unshipped.bills:
            key = LINE_OF_CATEGORY.get(b.cost_category, "other")
            converted = money.to_base(b.amount, b.currency, b.bill_date)
            if converted is None:
                parts.unconverted = True
            else:
                parts.put("actual", key, converted)
        for g in unshipped.goods:
            converted = money.to_base(g.amount, g.currency, g.bill_date)
            if converted is None:
                parts.unconverted = True
            else:
                parts.put("actual", "product_cost", converted)
        return parts

    # ------------------------------------------------------------ output

    def _read(
        self,
        subject: str,
        subject_id: uuid.UUID,
        shipment_id: uuid.UUID | None,
        base: str,
        parts: Parts,
    ) -> MarginRead:
        lines = []
        for key in LINE_KEYS:
            costed = parts.costed.get(key)
            actual = parts.actual.get(key)
            kind = "income" if key in ("revenue", "incentives") else "cost"
            if key == "fx":
                kind = "cost" if (actual is not None and actual < 0) else "income"
                actual = None if actual is None else abs(actual)
            lines.append(
                MarginLineRead(
                    key=key,
                    label=copy.MARGIN_LINE_LABELS[key],
                    kind=kind,
                    costed=costed,
                    actual=actual,
                )
            )
        costed_margin = margin_of(parts.costed)
        actual_margin = margin_of(parts.actual)
        reasons = sorted(parts.reasons)
        return MarginRead(
            subject_type=subject,
            subject_id=subject_id,
            shipment_id=shipment_id,
            currency=base,
            lines=lines,
            costed_margin=costed_margin,
            actual_margin=actual_margin,
            costed_margin_pct=margin_pct(costed_margin, parts.costed.get("revenue")),
            actual_margin_pct=margin_pct(actual_margin, parts.actual.get("revenue")),
            amounts_visible=True,
            provisional=bool(reasons),
            provisional_reasons=reasons,
            unconverted=parts.unconverted,
        )

    @staticmethod
    def _hidden(
        subject: str, subject_id: uuid.UUID, shipment_id: uuid.UUID | None, base: str
    ) -> MarginRead:
        """Without margin visibility (ADR 0145): the lines, no amount."""
        return MarginRead(
            subject_type=subject,
            subject_id=subject_id,
            shipment_id=shipment_id,
            currency=base,
            lines=[
                MarginLineRead(
                    key=key,
                    label=copy.MARGIN_LINE_LABELS[key],
                    kind="income" if key in ("revenue", "incentives", "fx") else "cost",
                    costed=None,
                    actual=None,
                )
                for key in LINE_KEYS
            ],
            costed_margin=None,
            actual_margin=None,
            costed_margin_pct=None,
            actual_margin_pct=None,
            amounts_visible=False,
            provisional=False,
            provisional_reasons=[],
            unconverted=False,
        )
