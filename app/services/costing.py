"""Cost sheets: the Incoterms 2020 price ladder and the reverse calculation. Pure functions over
`Decimal`, no I/O, no floats (ADRs 0023, 0086).

For every term on the ladder (EXW, FCA, FAS, FOB, CFR, CIF, CPT, CIP, DAP, DPU, DDP) and every
line, the price covers the line's own cost (goods and packing), the cost elements whose stage the
term covers (`TERM_STAGES`) and the margin:

    P = C / (1 - m - p)

C is the fixed cost of the line at that term (per-unit and per-lot amounts, converted to the
sheet currency), m the margin as a share of the price and p the sum of the percentage elements
the term covers (commission, finance, bank charges on the price; insurance as rate x cover of the
price, since the insured value contains the premium; duties as a share of a DDP price). The
reverse calculation solves the same equation for m from a target unit price at one term, and
prices the other terms with that margin.

Per-lot amounts are allocated to lines in proportion to their goods-and-packing cost (equally when
that is zero). Export incentives (country-pack programmes such as RoDTEP or duty drawback) are a
share of the FOB value; they don't lower the price, they are shown as extra income next to the
margin for every term except EXW (the buyer exports under EXW).

Rounding (ADR 0023): unit prices keep 4 decimals; each printed amount (line total, each component
total, each incentive) is rounded once, half up, to the currency's minor unit. The margin is the
price total less the printed components, so a column always adds up to its total.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from app.core import copy
from app.core.order_constants import IncotermCode
from app.core.sales_constants import (
    ELEMENT_STAGE,
    LADDER,
    TERM_STAGES,
    CostBasis,
    CostElementCode,
    CostStage,
)
from app.validators.iso import minor_units

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
UNIT_PRICE_QUANTUM = Decimal("0.0001")
PCT_QUANTUM = Decimal("0.01")
DEFAULT_COVER_PCT = Decimal(110)
MAX_AMOUNT = Decimal("99999999999999.9999")
_PRECISION = 80
GOODS = "goods"
# Element codes whose amount may be a percentage of the price.
PERCENT_CODES = frozenset(
    {
        CostElementCode.INSURANCE,
        CostElementCode.FINANCE,
        CostElementCode.COMMISSION,
        CostElementCode.BANK_CHARGES,
        CostElementCode.DUTIES_TAXES,
        CostElementCode.OTHER,
    }
)


class CostingError(ValueError):
    """Inputs that can't be costed. `code` is stable; `message` is display copy."""

    def __init__(self, code: str, /, **params: object) -> None:
        self.code = code
        self.params = params
        self.message = copy.COSTING[code].format(**params)
        super().__init__(self.message)


# ---------------------------------------------------------------- inputs


def _decimal(name: str, value: object, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if isinstance(value, float):
        raise TypeError(f"{name} is a float; amounts must be Decimal")
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal, not {type(value).__name__}")
    if not value.is_finite():
        raise CostingError("not_finite")


@dataclass(frozen=True)
class FxRateIn:
    """1 `base` = `rate` `quote`."""

    base: str
    quote: str
    rate: Decimal
    source: str = "given"
    rate_date: date | None = None

    def __post_init__(self) -> None:
        _decimal("rate", self.rate)


@dataclass(frozen=True)
class CostLineIn:
    quantity: Decimal
    unit: str
    # Per unit of `unit`, in `cost_currency` (the sheet currency when None).
    unit_cost: Decimal = ZERO
    packing_cost: Decimal = ZERO
    cost_currency: str | None = None
    # Reverse calculation: the price per unit the buyer wants at the target term.
    target_unit_price: Decimal | None = None
    ref: str | None = None

    def __post_init__(self) -> None:
        _decimal("quantity", self.quantity)
        _decimal("unit_cost", self.unit_cost)
        _decimal("packing_cost", self.packing_cost)
        _decimal("target_unit_price", self.target_unit_price, optional=True)


@dataclass(frozen=True)
class ElementIn:
    code: CostElementCode
    basis: CostBasis
    amount: Decimal | None = None
    currency: str | None = None
    rate_pct: Decimal | None = None
    # Insurance only: the insured share of the price (110% by default).
    cover_pct: Decimal | None = None
    # `other` may say where it arises; every other code has its fixed stage.
    stage: CostStage | None = None
    # 1-based: the element belongs to one line only.
    line: int | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        _decimal("amount", self.amount, optional=True)
        _decimal("rate_pct", self.rate_pct, optional=True)
        _decimal("cover_pct", self.cover_pct, optional=True)

    @property
    def effective_stage(self) -> CostStage:
        if self.code is CostElementCode.OTHER and self.stage is not None:
            return self.stage
        return ELEMENT_STAGE[self.code]


@dataclass(frozen=True)
class IncentiveLineIn:
    """A rate for one line (pack data, ADR 0138): `line` is the 0-based line index. A cap limits
    the amount per unit of the line's own unit, in `cap_currency` (converted with the sheet's
    exchange rates)."""

    line: int
    rate_pct: Decimal
    cap_per_unit: Decimal | None = None
    cap_currency: str | None = None

    def __post_init__(self) -> None:
        _decimal("rate_pct", self.rate_pct)
        _decimal("cap_per_unit", self.cap_per_unit, optional=True)


@dataclass(frozen=True)
class IncentiveIn:
    """One programme: a single rate on the whole FOB value (typed by a person), or a rate per
    line read from the country pack (`lines`; lines without one earn nothing)."""

    code: str
    name: str
    rate_pct: Decimal | None = None
    lines: tuple[IncentiveLineIn, ...] = ()

    def __post_init__(self) -> None:
        _decimal("rate_pct", self.rate_pct, optional=True)


@dataclass(frozen=True)
class CostingInput:
    currency: str
    lines: Sequence[CostLineIn]
    elements: Sequence[ElementIn] = ()
    # Target margin as a share of the price (%); lines with a target price derive their own.
    margin_pct: Decimal | None = None
    # The term the targets are quoted at (default: `incoterm`).
    target_incoterm: IncotermCode | None = None
    # The term the quotation uses (marked `selected` on the ladder).
    incoterm: IncotermCode | None = None
    fx_rates: Sequence[FxRateIn] = ()
    incentives: Sequence[IncentiveIn] = ()

    def __post_init__(self) -> None:
        _decimal("margin_pct", self.margin_pct, optional=True)


# ---------------------------------------------------------------- results


@dataclass(frozen=True)
class ComponentResult:
    code: str
    stage: CostStage
    label: str
    amount: Decimal
    percent: bool


@dataclass(frozen=True)
class LineTermResult:
    ref: str | None
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal
    # Everything but the margin, per unit (4 decimals).
    unit_cost: Decimal
    # Exact (unrounded) values, for applying the sheet to a quotation.
    exact_price: Decimal
    # Everything but the margin (fixed costs and percentages of the price).
    exact_cost: Decimal
    exact_by_stage: dict[CostStage, Decimal]


@dataclass(frozen=True)
class IncentiveLineResult:
    ref: str | None
    rate_pct: Decimal
    amount: Decimal
    # The cap, not the rate, decided the amount.
    capped: bool


@dataclass(frozen=True)
class IncentiveResult:
    code: str
    name: str
    # None when the rate is per line (pack data).
    rate_pct: Decimal | None
    amount: Decimal
    lines: tuple[IncentiveLineResult, ...] = ()


@dataclass(frozen=True)
class TermResult:
    incoterm: IncotermCode
    selected: bool
    lines: tuple[LineTermResult, ...]
    components: tuple[ComponentResult, ...]
    cost_total: Decimal
    percent_total: Decimal
    price_total: Decimal
    margin_amount: Decimal
    margin_pct: Decimal | None
    incentives: tuple[IncentiveResult, ...]
    incentives_total: Decimal
    margin_with_incentives: Decimal
    margin_with_incentives_pct: Decimal | None


@dataclass(frozen=True)
class LineMargin:
    ref: str | None
    # Margin on the price, % (2 decimals for display); `from_target` when solved from a target.
    margin_pct: Decimal
    from_target: bool


@dataclass(frozen=True)
class CostingResult:
    currency: str
    minor_units: int
    terms: tuple[TermResult, ...]
    margins: tuple[LineMargin, ...]
    fx_used: tuple[FxRateIn, ...] = field(default_factory=tuple)

    def term(self, incoterm: IncotermCode) -> TermResult:
        return next(t for t in self.terms if t.incoterm is incoterm)


# ---------------------------------------------------------------- helpers


def _digits(currency: str) -> int:
    digits = minor_units(currency) if currency == currency.strip().upper() else None
    if digits is None:
        raise CostingError("unknown_currency", currency=currency)
    return digits


def _round(amount: Decimal, quantum: Decimal) -> Decimal:
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    if whole == ZERO:
        return None
    return _round(part * HUNDRED / whole, PCT_QUANTUM)


class _Fx:
    """Converts amounts into the sheet currency; remembers which rates were used."""

    def __init__(self, currency: str, rates: Sequence[FxRateIn]) -> None:
        self._currency = currency
        self._rates = rates
        self.used: dict[tuple[str, str], FxRateIn] = {}

    def factor(self, currency: str | None) -> Decimal:
        if currency is None or currency == self._currency:
            return ONE
        for r in self._rates:
            if r.rate <= ZERO:
                raise CostingError("fx_rate_not_positive", base=r.base, quote=r.quote)
            if (r.base, r.quote) == (currency, self._currency):
                self.used[(r.base, r.quote)] = r
                return r.rate
            if (r.base, r.quote) == (self._currency, currency):
                self.used[(r.base, r.quote)] = r
                return ONE / r.rate
        raise CostingError("fx_rate_missing", currency=currency, to=self._currency)


@dataclass
class _Line:
    quantity: Decimal
    unit: str
    ref: str | None
    # Exact fixed amounts per component (code -> (stage, amount)), sheet currency.
    fixed: dict[str, tuple[CostStage, Decimal]]
    # Percentage elements: (code, stage, share of the price).
    percent: list[tuple[str, CostStage, Decimal]]
    target: Decimal | None
    margin: Decimal = ZERO
    from_target: bool = False


def _validate(data: CostingInput) -> None:
    if not data.lines:
        raise CostingError("no_lines")
    if len(data.lines) > 200 or len(data.elements) > 100 or len(data.incentives) > 20:
        raise CostingError("too_many")
    _digits(data.currency)
    for line in data.lines:
        if line.quantity <= ZERO:
            raise CostingError("quantity_not_positive")
        if line.unit_cost < ZERO or line.packing_cost < ZERO:
            raise CostingError("negative_amount")
        if line.target_unit_price is not None and line.target_unit_price <= ZERO:
            raise CostingError("target_not_positive")
        if line.cost_currency is not None:
            _digits(line.cost_currency)
    if data.margin_pct is not None and not -HUNDRED < data.margin_pct < HUNDRED:
        raise CostingError("margin_out_of_range")
    if any(line.target_unit_price is None for line in data.lines) and data.margin_pct is None:
        raise CostingError("margin_required")
    if (
        any(line.target_unit_price is not None for line in data.lines)
        and (data.target_incoterm or data.incoterm) is None
    ):
        raise CostingError("target_incoterm_required")
    units = {line.unit for line in data.lines}
    seen: set[tuple[CostElementCode, int | None]] = set()
    for el in data.elements:
        key = (el.code, el.line)
        if el.code is not CostElementCode.OTHER and key in seen:
            raise CostingError("duplicate_element", code=el.code.value)
        seen.add(key)
        if el.line is not None and not 1 <= el.line <= len(data.lines):
            raise CostingError("element_line_unknown", line=el.line)
        if el.stage is not None and el.code is not CostElementCode.OTHER:
            raise CostingError("stage_only_other")
        if el.basis is CostBasis.PERCENT:
            if el.code not in PERCENT_CODES:
                raise CostingError("percent_not_allowed", code=el.code.value)
            if el.rate_pct is None or el.amount is not None:
                raise CostingError("percent_needs_rate", code=el.code.value)
            if not ZERO <= el.rate_pct < HUNDRED:
                raise CostingError("percent_out_of_range")
        else:
            if el.amount is None or el.rate_pct is not None:
                raise CostingError("amount_needs_amount", code=el.code.value)
            if el.amount < ZERO:
                raise CostingError("negative_amount")
            if el.amount > MAX_AMOUNT:
                raise CostingError("amount_too_large")
            if el.currency is not None:
                _digits(el.currency)
            if el.basis is CostBasis.PER_UNIT and el.line is None and len(units) > 1:
                raise CostingError("per_unit_mixed_units", code=el.code.value)
        if el.cover_pct is not None:
            if el.code is not CostElementCode.INSURANCE or el.basis is not CostBasis.PERCENT:
                raise CostingError("cover_only_insurance")
            if not Decimal(100) <= el.cover_pct <= Decimal(200):
                raise CostingError("cover_out_of_range")
    codes = set()
    for inc in data.incentives:
        if inc.code in codes:
            raise CostingError("duplicate_incentive", code=inc.code)
        codes.add(inc.code)
        if inc.rate_pct is not None and inc.lines:
            raise CostingError("incentive_rate_or_lines", code=inc.code)
        if inc.rate_pct is not None and not ZERO <= inc.rate_pct < HUNDRED:
            raise CostingError("percent_out_of_range")
        seen_lines: set[int] = set()
        for ln in inc.lines:
            if not 0 <= ln.line < len(data.lines) or ln.line in seen_lines:
                raise CostingError("incentive_line_unknown", code=inc.code, line=ln.line + 1)
            seen_lines.add(ln.line)
            if not ZERO <= ln.rate_pct < HUNDRED:
                raise CostingError("percent_out_of_range")
            if (ln.cap_per_unit is None) != (ln.cap_currency is None):
                raise CostingError("incentive_cap_currency", code=inc.code)
            if ln.cap_per_unit is not None and ln.cap_per_unit < ZERO:
                raise CostingError("negative_amount")
            if ln.cap_currency is not None:
                _digits(ln.cap_currency)


def _build_lines(data: CostingInput, fx: _Fx) -> list[_Line]:
    lines: list[_Line] = []
    for ln in data.lines:
        factor = fx.factor(ln.cost_currency)
        fixed: dict[str, tuple[CostStage, Decimal]] = {
            GOODS: (CostStage.ORIGIN, ln.unit_cost * ln.quantity * factor)
        }
        if ln.packing_cost:
            fixed[CostElementCode.PACKING.value] = (
                CostStage.ORIGIN,
                ln.packing_cost * ln.quantity * factor,
            )
        lines.append(
            _Line(
                quantity=ln.quantity,
                unit=ln.unit,
                ref=ln.ref,
                fixed=fixed,
                percent=[],
                target=ln.target_unit_price,
            )
        )
    bases = [sum((amt for _, amt in ln.fixed.values()), ZERO) for ln in lines]
    total_base = sum(bases, ZERO)

    def add(line: _Line, key: str, stage: CostStage, amount: Decimal) -> None:
        prev = line.fixed.get(key)
        line.fixed[key] = (stage, (prev[1] if prev else ZERO) + amount)

    for el in data.elements:
        stage = el.effective_stage
        key = el.code.value
        targets = [lines[el.line - 1]] if el.line is not None else lines
        if el.basis is CostBasis.PERCENT:
            assert el.rate_pct is not None
            share = el.rate_pct / HUNDRED
            if el.code is CostElementCode.INSURANCE:
                share *= (el.cover_pct or DEFAULT_COVER_PCT) / HUNDRED
            for line in targets:
                line.percent.append((key, stage, share))
            continue
        assert el.amount is not None
        amount = el.amount * fx.factor(el.currency)
        if el.basis is CostBasis.PER_UNIT:
            for line in targets:
                add(line, key, stage, amount * line.quantity)
        elif el.line is not None:
            add(lines[el.line - 1], key, stage, amount)
        elif total_base > ZERO:
            for line, base in zip(lines, bases, strict=True):
                add(line, key, stage, amount * base / total_base)
        else:
            for line in lines:
                add(line, key, stage, amount / len(lines))
    return lines


def _fixed_at(line: _Line, term: IncotermCode) -> Decimal:
    stages = TERM_STAGES[term]
    return sum((amt for stage, amt in line.fixed.values() if stage in stages), ZERO)


def _share_at(line: _Line, term: IncotermCode) -> Decimal:
    stages = TERM_STAGES[term]
    return sum((share for _, stage, share in line.percent if stage in stages), ZERO)


def _label(code: str) -> str:
    return copy.COST_ELEMENT_LABELS.get(code, code.replace("_", " ").capitalize())


# ---------------------------------------------------------------- the calculation


def calculate(data: CostingInput) -> CostingResult:
    """Price every term of the ladder. Raises `CostingError` on input it can't cost."""
    _validate(data)
    quantum = Decimal(1).scaleb(-_digits(data.currency))
    fx = _Fx(data.currency, data.fx_rates)
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        lines = _build_lines(data, fx)
        target_term = data.target_incoterm or data.incoterm
        for ln in lines:
            if ln.target is not None:
                assert target_term is not None
                price = ln.target * ln.quantity
                ln.margin = ONE - _share_at(ln, target_term) - _fixed_at(ln, target_term) / price
                ln.from_target = True
            else:
                assert data.margin_pct is not None
                ln.margin = data.margin_pct / HUNDRED
        terms = [_term(term, lines, data, quantum) for term in LADDER]
        fob_term = next(t for t in terms if t.incoterm is IncotermCode.FOB)
        found = _incentives(fob_term, data.incentives, fx, quantum)
        terms = [_with_incentives(t, found) for t in terms]
    margins = tuple(
        LineMargin(ln.ref, _round(ln.margin * HUNDRED, PCT_QUANTUM), ln.from_target) for ln in lines
    )
    return CostingResult(
        currency=data.currency,
        minor_units=_digits(data.currency),
        terms=tuple(terms),
        margins=margins,
        fx_used=tuple(fx.used.values()),
    )


def _term(
    term: IncotermCode, lines: list[_Line], data: CostingInput, quantum: Decimal
) -> TermResult:
    stages = TERM_STAGES[term]
    line_results: list[LineTermResult] = []
    exact_components: dict[str, tuple[CostStage, Decimal, bool]] = {}
    for ln in lines:
        divisor = ONE - ln.margin - _share_at(ln, term)
        if divisor <= ZERO:
            raise CostingError("percentages_too_high", incoterm=term.value)
        fixed = _fixed_at(ln, term)
        price = fixed / divisor
        if price > MAX_AMOUNT:
            raise CostingError("amount_too_large")
        by_stage: dict[CostStage, Decimal] = {}
        for key, (stage, amount) in ln.fixed.items():
            if stage in stages:
                prev = exact_components.get(key)
                exact_components[key] = (stage, (prev[1] if prev else ZERO) + amount, False)
                by_stage[stage] = by_stage.get(stage, ZERO) + amount
        for key, stage, share in ln.percent:
            if stage in stages:
                amount = share * price
                prev = exact_components.get(key)
                exact_components[key] = (stage, (prev[1] if prev else ZERO) + amount, True)
                by_stage[stage] = by_stage.get(stage, ZERO) + amount
        unit_price = _round(price / ln.quantity, UNIT_PRICE_QUANTUM)
        line_results.append(
            LineTermResult(
                ref=ln.ref,
                quantity=ln.quantity,
                unit=ln.unit,
                unit_price=unit_price,
                line_total=_round(unit_price * ln.quantity, quantum),
                unit_cost=_round(price * (ONE - ln.margin) / ln.quantity, UNIT_PRICE_QUANTUM),
                exact_price=price,
                exact_cost=price * (ONE - ln.margin),
                exact_by_stage=by_stage,
            )
        )
    order = {code.value: i for i, code in enumerate(CostElementCode)}
    components = tuple(
        ComponentResult(
            code=key,
            stage=stage,
            label=_label(key),
            amount=_round(amount, quantum),
            percent=is_percent,
        )
        for key, (stage, amount, is_percent) in sorted(
            exact_components.items(), key=lambda kv: (kv[0] != GOODS, order.get(kv[0], 99))
        )
    )
    price_total = sum((r.line_total for r in line_results), ZERO)
    cost_total = sum((c.amount for c in components if not c.percent), ZERO)
    percent_total = sum((c.amount for c in components if c.percent), ZERO)
    margin = price_total - cost_total - percent_total
    return TermResult(
        incoterm=term,
        selected=term is data.incoterm,
        lines=tuple(line_results),
        components=components,
        cost_total=cost_total,
        percent_total=percent_total,
        price_total=price_total,
        margin_amount=margin,
        margin_pct=_pct(margin, price_total),
        incentives=(),
        incentives_total=ZERO,
        margin_with_incentives=margin,
        margin_with_incentives_pct=_pct(margin, price_total),
    )


def _incentives(
    fob: TermResult, incentives: Sequence[IncentiveIn], fx: _Fx, quantum: Decimal
) -> tuple[IncentiveResult, ...]:
    """Each programme's amount on the FOB value: one rate on the total, or per line (each line
    rounded once, never above its cap; the programme's amount is the sum of its printed lines)."""
    out: list[IncentiveResult] = []
    for inc in incentives:
        if inc.rate_pct is not None:
            amount = _round(fob.price_total * inc.rate_pct / HUNDRED, quantum)
            out.append(IncentiveResult(inc.code, inc.name, inc.rate_pct, amount))
            continue
        lines: list[IncentiveLineResult] = []
        for ln in sorted(inc.lines, key=lambda x: x.line):
            priced = fob.lines[ln.line]
            exact = priced.line_total * ln.rate_pct / HUNDRED
            capped = False
            if ln.cap_per_unit is not None:
                limit = ln.cap_per_unit * priced.quantity * fx.factor(ln.cap_currency)
                if limit < exact:
                    exact, capped = limit, True
            lines.append(
                IncentiveLineResult(priced.ref, ln.rate_pct, _round(exact, quantum), capped)
            )
        total = sum((x.amount for x in lines), ZERO)
        out.append(IncentiveResult(inc.code, inc.name, None, total, tuple(lines)))
    return tuple(out)


def _with_incentives(term: TermResult, found: tuple[IncentiveResult, ...]) -> TermResult:
    if term.incoterm is IncotermCode.EXW or not found:
        return term
    total = sum((i.amount for i in found), ZERO)
    with_inc = term.margin_amount + total
    return TermResult(
        incoterm=term.incoterm,
        selected=term.selected,
        lines=term.lines,
        components=term.components,
        cost_total=term.cost_total,
        percent_total=term.percent_total,
        price_total=term.price_total,
        margin_amount=term.margin_amount,
        margin_pct=term.margin_pct,
        incentives=found,
        incentives_total=total,
        margin_with_incentives=with_inc,
        margin_with_incentives_pct=_pct(with_inc, term.price_total),
    )
