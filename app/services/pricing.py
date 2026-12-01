"""Quotation and order arithmetic: pure functions over `Decimal`, no I/O, no floats (ADR 0023).

Rules
- A line's amount is quantity x unit price. Unit prices keep their 4 stored decimals; they are never
  rounded to the currency's minor unit.
- Every printed amount (line gross, line discount, header discount, freight, insurance) is rounded
  ONCE, from its exact value, to the currency's ISO 4217 minor unit (JPY 0, USD 2, KWD 3), half up.
  Totals are exact sums of printed amounts, so a document's total always equals the sum of its
  lines and charges. `exact_total` and `rounding_difference` show the drift from unrounded maths.
- Freight and insurance follow the Incoterm: E/F terms carry neither; CFR/CPT carry freight only;
  CIF/CIP must carry both; D terms carry freight and may show insurance.
- Insurance from a rate is the premium on `cover`% (110% by default) of the CIF value, which itself
  contains the premium: I = r*k*(G + F) / (1 - r*k).
- One currency: every line (and its supplier cost) must be in the quotation currency.
- Margin = goods value (after discounts, before freight/insurance) - supplier cost, only when every
  line has a cost. Freight and insurance are pass-through.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import StrEnum

from app.core import copy
from app.core.order_constants import IncotermCode
from app.validators.incoterms import INCOTERMS_2020
from app.validators.iso import minor_units

ZERO = Decimal(0)
HUNDRED = Decimal(100)
DEFAULT_COVER_PCT = Decimal(110)
MIN_COVER_PCT = Decimal(100)
MAX_COVER_PCT = Decimal(200)
# NUMERIC(18,4): every stored amount must fit.
MAX_AMOUNT = Decimal("99999999999999.9999")
# Products of two NUMERIC(18,4) values need up to 36 significant digits; leave headroom.
_PRECISION = 80
PCT_QUANTUM = Decimal("0.01")


class ChargeRule(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    FORBIDDEN = "forbidden"


# From the shared Incoterms 2020 table (app/validators/incoterms.py).
FREIGHT_INCLUDED = frozenset(
    i for i in IncotermCode if INCOTERMS_2020[i.value].seller_pays_main_carriage
)
INSURANCE_REQUIRED = frozenset(i for i in IncotermCode if INCOTERMS_2020[i.value].seller_insures)
# D terms: the seller carries the risk to destination, so it may show insurance it buys for itself.
INSURANCE_OPTIONAL = frozenset(
    i for i in FREIGHT_INCLUDED - INSURANCE_REQUIRED if i.value.startswith("D")
)


def charge_rules(incoterm: IncotermCode | None) -> tuple[ChargeRule, ChargeRule]:
    """(freight, insurance) rule for an Incoterm. No Incoterm (a domestic purchase): both optional."""
    if incoterm is None:
        return ChargeRule.OPTIONAL, ChargeRule.OPTIONAL
    freight = ChargeRule.REQUIRED if incoterm in FREIGHT_INCLUDED else ChargeRule.FORBIDDEN
    if incoterm in INSURANCE_REQUIRED:
        insurance = ChargeRule.REQUIRED
    elif incoterm in INSURANCE_OPTIONAL:
        insurance = ChargeRule.OPTIONAL
    else:
        insurance = ChargeRule.FORBIDDEN
    return freight, insurance


# ---------------------------------------------------------------- errors


class PricingError(ValueError):
    """Inputs that can't be priced. `code` is stable; `message` is display copy."""

    def __init__(self, code: str, **params: object) -> None:
        self.code = code
        self.params = params
        self.message = copy.PRICING[code].format(**params)
        super().__init__(self.message)


class IncompletePricingError(PricingError):
    """Valid so far, but a price, the freight or the insurance is still missing (a draft)."""

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = tuple(missing)
        super().__init__("incomplete", missing=", ".join(self.missing))


# ---------------------------------------------------------------- inputs


def _decimal(name: str, value: object, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if isinstance(value, float):
        raise TypeError(f"{name} is a float; amounts must be Decimal")
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal, not {type(value).__name__}")


@dataclass(frozen=True)
class LineInput:
    quantity: Decimal
    unit_price: Decimal | None
    discount_pct: Decimal = ZERO
    unit_cost: Decimal | None = None
    # When given, must equal the quotation currency.
    currency: str | None = None
    cost_currency: str | None = None

    def __post_init__(self) -> None:
        _decimal("quantity", self.quantity)
        _decimal("unit_price", self.unit_price, optional=True)
        _decimal("discount_pct", self.discount_pct)
        _decimal("unit_cost", self.unit_cost, optional=True)


@dataclass(frozen=True)
class QuoteInput:
    currency: str
    incoterm: IncotermCode | None
    lines: Sequence[LineInput]
    freight: Decimal | None = None
    insurance: Decimal | None = None
    # Premium as a percentage of the insured value (0.15 means 0.15%).
    insurance_rate_pct: Decimal | None = None
    insurance_cover_pct: Decimal = DEFAULT_COVER_PCT
    discount_pct: Decimal | None = None
    discount_amount: Decimal | None = None

    def __post_init__(self) -> None:
        for name in (
            "freight",
            "insurance",
            "insurance_rate_pct",
            "discount_pct",
            "discount_amount",
        ):
            _decimal(name, getattr(self, name), optional=True)
        _decimal("insurance_cover_pct", self.insurance_cover_pct)


# ---------------------------------------------------------------- results


@dataclass(frozen=True)
class LineResult:
    gross: Decimal
    discount: Decimal
    net: Decimal
    cost: Decimal | None


@dataclass(frozen=True)
class QuoteResult:
    currency: str
    minor_units: int
    lines: tuple[LineResult, ...]
    subtotal: Decimal
    discount: Decimal
    goods_value: Decimal
    freight: Decimal
    insurance: Decimal
    insured_value: Decimal | None
    total: Decimal
    exact_total: Decimal
    cost_total: Decimal | None
    margin: Decimal | None
    margin_pct: Decimal | None
    rounding_difference: Decimal = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rounding_difference", self.total - self.exact_total)


# ---------------------------------------------------------------- helpers


def _digits(currency: str) -> int:
    """ISO 4217 minor unit (app/validators/iso.py); unknown or non-money codes are refused."""
    digits = minor_units(currency) if currency == currency.strip().upper() else None
    if digits is None:
        raise PricingError("unknown_currency", currency=currency)
    return digits


def _quantum(currency: str) -> Decimal:
    return Decimal(1).scaleb(-_digits(currency))


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round to `currency`'s minor unit, half up (commercial rounding on documents)."""
    _decimal("amount", amount)
    if not amount.is_finite():
        raise PricingError("not_finite")
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        return amount.quantize(_quantum(currency), rounding=ROUND_HALF_UP)


def advance_amount(total: Decimal, pct: Decimal, currency: str) -> Decimal:
    """Advance due on a proforma: `pct`% of `total`, rounded once."""
    _decimal("total", total)
    _decimal("pct", pct)
    _percent(pct)
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        return round_money(total * pct / HUNDRED, currency)


def _finite(*values: Decimal | None) -> None:
    for v in values:
        if v is not None and not v.is_finite():
            raise PricingError("not_finite")


def _percent(value: Decimal, *, allow_zero: bool = True) -> None:
    if value < ZERO or value > HUNDRED or (not allow_zero and value == ZERO):
        raise PricingError("percent_out_of_range")


def _non_negative(value: Decimal | None) -> None:
    if value is not None and value < ZERO:
        raise PricingError("negative_amount")


def _fits_minor_unit(value: Decimal | None, quantum: Decimal, currency: str) -> None:
    if value is not None and value != value.quantize(quantum, rounding=ROUND_HALF_UP):
        raise PricingError("too_precise", currency=currency)


def _check_size(*values: Decimal | None) -> None:
    for v in values:
        if v is not None and abs(v) > MAX_AMOUNT:
            raise PricingError("amount_too_large")


def _name(incoterm: IncotermCode | None) -> str:
    return incoterm.value if incoterm is not None else "-"


def _validate(q: QuoteInput, quantum: Decimal) -> list[str]:
    """Raise on inconsistent inputs; return what's missing (empty when priceable)."""
    if not q.lines:
        raise PricingError("no_lines")
    _finite(
        q.freight,
        q.insurance,
        q.insurance_rate_pct,
        q.insurance_cover_pct,
        q.discount_pct,
        q.discount_amount,
    )
    missing: list[str] = []
    for no, ln in enumerate(q.lines, start=1):
        _finite(ln.quantity, ln.unit_price, ln.discount_pct, ln.unit_cost)
        if ln.currency is not None and ln.currency != q.currency:
            raise PricingError("currency_mismatch", currency=ln.currency, expected=q.currency)
        if ln.cost_currency is not None and ln.cost_currency != q.currency:
            raise PricingError("currency_mismatch", currency=ln.cost_currency, expected=q.currency)
        if ln.quantity <= ZERO:
            raise PricingError("quantity_not_positive")
        _non_negative(ln.unit_price)
        _non_negative(ln.unit_cost)
        _percent(ln.discount_pct)
        if ln.unit_price is None:
            missing.append(f"price:{no}")

    if q.discount_pct is not None and q.discount_amount is not None:
        raise PricingError("discount_both")
    if q.discount_pct is not None:
        _percent(q.discount_pct)
    _non_negative(q.discount_amount)
    _fits_minor_unit(q.discount_amount, quantum, q.currency)

    freight_rule, insurance_rule = charge_rules(q.incoterm)
    _non_negative(q.freight)
    _non_negative(q.insurance)
    _fits_minor_unit(q.freight, quantum, q.currency)
    _fits_minor_unit(q.insurance, quantum, q.currency)
    has_freight = q.freight is not None and q.freight > ZERO
    has_insurance = (q.insurance is not None and q.insurance > ZERO) or (
        q.insurance_rate_pct is not None
    )
    if freight_rule is ChargeRule.FORBIDDEN and has_freight:
        raise PricingError("freight_not_allowed", incoterm=_name(q.incoterm))
    if insurance_rule is ChargeRule.FORBIDDEN and has_insurance:
        raise PricingError("insurance_not_allowed", incoterm=_name(q.incoterm))
    if q.insurance is not None and q.insurance_rate_pct is not None:
        raise PricingError("insurance_both")
    if q.insurance_rate_pct is not None:
        _percent(q.insurance_rate_pct, allow_zero=False)
        if not MIN_COVER_PCT <= q.insurance_cover_pct <= MAX_COVER_PCT:
            raise PricingError("cover_out_of_range")
        if q.insurance_rate_pct * q.insurance_cover_pct >= HUNDRED * HUNDRED:
            raise PricingError("insurance_rate_too_high")
    if freight_rule is ChargeRule.REQUIRED and not has_freight:
        if q.freight is not None:  # given as zero: a C/D price must really include freight
            raise PricingError("freight_required", incoterm=_name(q.incoterm))
        missing.append("freight")
    if insurance_rule is ChargeRule.REQUIRED and not has_insurance:
        missing.append("insurance")
    return missing


# ---------------------------------------------------------------- the calculation


def price_line(line: LineInput, currency: str) -> LineResult | None:
    """Amounts for one line on its own (for drafts still missing other values). None without a
    price. Same rounding as `price`."""
    quantum = _quantum(currency)
    _finite(line.quantity, line.unit_price, line.discount_pct, line.unit_cost)
    if line.unit_price is None:
        return None
    if line.quantity <= ZERO:
        raise PricingError("quantity_not_positive")
    _non_negative(line.unit_price)
    _non_negative(line.unit_cost)
    _percent(line.discount_pct)
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        exact_gross = line.quantity * line.unit_price
        gross = exact_gross.quantize(quantum, rounding=ROUND_HALF_UP)
        discount = (exact_gross * line.discount_pct / HUNDRED).quantize(
            quantum, rounding=ROUND_HALF_UP
        )
        cost = (
            (line.quantity * line.unit_cost).quantize(quantum, rounding=ROUND_HALF_UP)
            if line.unit_cost is not None
            else None
        )
    _check_size(exact_gross)
    return LineResult(gross, discount, gross - discount, cost)


def price(q: QuoteInput) -> QuoteResult:
    """Price a quotation or order. Raises `PricingError` / `IncompletePricingError`."""
    quantum = _quantum(q.currency)
    missing = _validate(q, quantum)
    if missing:
        raise IncompletePricingError(missing)

    def rnd(value: Decimal) -> Decimal:
        return value.quantize(quantum, rounding=ROUND_HALF_UP)

    with localcontext() as ctx:
        ctx.prec = _PRECISION
        line_results: list[LineResult] = []
        exact_subtotal = ZERO
        costs: list[Decimal] = []
        for ln in q.lines:
            assert ln.unit_price is not None  # checked by _validate
            exact_gross = ln.quantity * ln.unit_price
            exact_discount = exact_gross * ln.discount_pct / HUNDRED
            gross, discount = rnd(exact_gross), rnd(exact_discount)
            cost = rnd(ln.quantity * ln.unit_cost) if ln.unit_cost is not None else None
            if cost is not None:
                costs.append(cost)
            _check_size(exact_gross, cost)
            line_results.append(LineResult(gross, discount, gross - discount, cost))
            exact_subtotal += exact_gross - exact_discount

        subtotal = sum((r.net for r in line_results), ZERO)
        if q.discount_pct is not None:
            discount = rnd(subtotal * q.discount_pct / HUNDRED)
            exact_discount_total = exact_subtotal * q.discount_pct / HUNDRED
        else:
            discount = rnd(q.discount_amount) if q.discount_amount is not None else rnd(ZERO)
            exact_discount_total = discount
        if discount > subtotal:
            raise PricingError("discount_exceeds_subtotal")
        goods = subtotal - discount
        exact_goods = exact_subtotal - exact_discount_total

        freight = rnd(q.freight) if q.freight is not None else rnd(ZERO)
        insured_value: Decimal | None = None
        if q.insurance_rate_pct is not None:
            rk = q.insurance_rate_pct / HUNDRED * q.insurance_cover_pct / HUNDRED
            insurance = rnd(rk * (goods + freight) / (1 - rk))
            exact_insurance = rk * (exact_goods + freight) / (1 - rk)
            insured_value = rnd((goods + freight + insurance) * q.insurance_cover_pct / HUNDRED)
        else:
            insurance = rnd(q.insurance) if q.insurance is not None else rnd(ZERO)
            exact_insurance = insurance

        total = goods + freight + insurance
        exact_total = exact_goods + freight + exact_insurance
        _check_size(subtotal, goods, insurance, total, insured_value)

        cost_total: Decimal | None = None
        margin: Decimal | None = None
        margin_pct: Decimal | None = None
        if len(costs) == len(q.lines):
            cost_total = sum(costs, ZERO)
            margin = goods - cost_total
            if goods > ZERO:
                margin_pct = (margin * HUNDRED / goods).quantize(PCT_QUANTUM, ROUND_HALF_UP)

    return QuoteResult(
        currency=q.currency,
        minor_units=_digits(q.currency),
        lines=tuple(line_results),
        subtotal=subtotal,
        discount=discount,
        goods_value=goods,
        freight=freight,
        insurance=insurance,
        insured_value=insured_value,
        total=total,
        exact_total=exact_total,
        cost_total=cost_total,
        margin=margin,
        margin_pct=margin_pct,
    )
