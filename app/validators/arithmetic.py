"""Document arithmetic with Decimal only (floats raise TypeError).

Line totals are rounded to the currency's minor unit with ROUND_HALF_UP (commercial rounding on
invoices) before comparison; tolerances are absolute amounts in the document currency. Weight
checks convert both sides to kilograms first, so mixed units (kg vs lb vs MT) compare correctly.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.validators.codes import ValidationCode
from app.validators.incoterms import includes_insurance, includes_main_carriage
from app.validators.iso import minor_units
from app.validators.result import Issue, Result, failed, issue, passed, warning
from app.validators.units import Dimension, Quantity

ZERO = Decimal(0)
DEFAULT_AMOUNT_TOLERANCE = Decimal("0.01")
DEFAULT_WEIGHT_TOLERANCE_PCT = Decimal("0.5")


def _require_decimal(**values: object) -> None:
    for name, v in values.items():
        if v is not None and not isinstance(v, Decimal):
            raise TypeError(f"{name} must be a Decimal, never {type(v).__name__}")


def round_money(amount: Decimal, currency: str | None) -> Decimal:
    """Round to the currency's minor unit (2 when unknown or not given)."""
    digits = minor_units(currency) if currency else None
    exp = Decimal(1).scaleb(-(2 if digits is None else digits))
    return amount.quantize(exp, rounding=ROUND_HALF_UP)


def _fmt(v: Decimal) -> str:
    return format(v, "f")


def _fmt_weight(v: Decimal) -> str:
    """Weights to the gram, without trailing zeros: 1000.000 -> '1000', 2.50 -> '2.5'."""
    return format(v.quantize(Decimal("0.001")).normalize(), "f")


def check_line_total(
    quantity: Decimal,
    unit_price: Decimal,
    stated_total: Decimal,
    *,
    currency: str | None = None,
    tolerance: Decimal = DEFAULT_AMOUNT_TOLERANCE,
) -> Result[Decimal]:
    """stated_total ≈ quantity x unit_price. Returns the expected total."""
    _require_decimal(quantity=quantity, unit_price=unit_price, stated_total=stated_total)
    if quantity < 0 or unit_price < 0:
        return failed(ValidationCode.NEGATIVE, field="Quantity and price")
    expected = round_money(quantity * unit_price, currency)
    if abs(expected - stated_total) > tolerance:
        return failed(
            ValidationCode.LINE_TOTAL_MISMATCH,
            expected,
            stated=_fmt(stated_total),
            expected=_fmt(expected),
            quantity=_fmt(quantity),
            price=_fmt(unit_price),
        )
    return passed(expected)


@dataclass(frozen=True, slots=True)
class InvoiceCharges:
    freight: Decimal = ZERO
    insurance: Decimal = ZERO
    other: Decimal = ZERO
    discount: Decimal = ZERO


def expected_invoice_total(
    line_totals: Iterable[Decimal], charges: InvoiceCharges = InvoiceCharges()
) -> Decimal:
    lines = list(line_totals)
    _require_decimal(**{f"line_{i}": v for i, v in enumerate(lines)})
    _require_decimal(
        freight=charges.freight,
        insurance=charges.insurance,
        other=charges.other,
        discount=charges.discount,
    )
    return sum(lines, ZERO) + charges.freight + charges.insurance + charges.other - charges.discount


def check_invoice_total(
    line_totals: Iterable[Decimal],
    stated_total: Decimal,
    *,
    incoterm: str | None = None,
    charges: InvoiceCharges = InvoiceCharges(),
    currency: str | None = None,
    tolerance: Decimal = DEFAULT_AMOUNT_TOLERANCE,
) -> Result[Decimal]:
    """Invoice total = Σ line totals + freight + insurance + other - discount.

    With an Incoterm, freight on an invoice whose rule excludes main carriage (EXW, FCA, FAS,
    FOB) and insurance on a rule that doesn't require it are flagged as warnings: they are
    legitimate only if separately agreed.
    """
    _require_decimal(stated_total=stated_total)
    expected = round_money(expected_invoice_total(line_totals, charges), currency)
    issues: list[Issue] = []
    if incoterm:
        term = incoterm.strip().upper()
        if charges.freight > 0 and not includes_main_carriage(term):
            issues.append(warning(ValidationCode.FREIGHT_NOT_EXPECTED, term=term))
        if charges.insurance > 0 and not includes_insurance(term):
            issues.append(warning(ValidationCode.INSURANCE_NOT_EXPECTED, term=term))
    if abs(expected - stated_total) > tolerance:
        issues.append(
            issue(
                ValidationCode.INVOICE_TOTAL_MISMATCH,
                stated=_fmt(stated_total),
                expected=_fmt(expected),
            )
        )
    return Result(value=expected, issues=tuple(issues))


def _kg(q: Quantity) -> Decimal:
    if q.dimension is not Dimension.MASS:
        raise ValueError(f"{q.unit} is not a unit of mass")
    return q.to("KGM").value


def _show(q: Quantity) -> str:
    return f"{_fmt_weight(q.value)} {q.unit}"


def check_gross_net(gross: Quantity, net: Quantity) -> Result[Decimal]:
    """Gross weight ≥ net weight. Returns gross in kg."""
    g, n = _kg(gross), _kg(net)
    if g < n:
        return failed(ValidationCode.GROSS_BELOW_NET, g, gross=_show(gross), net=_show(net))
    return passed(g)


def _within(a: Decimal, b: Decimal, pct: Decimal, absolute: Decimal) -> bool:
    return abs(a - b) <= max(absolute, abs(b) * pct / 100)


def check_packages_net_weight(
    packages: Decimal,
    unit_net_weight: Quantity,
    stated_net: Quantity,
    *,
    tolerance_pct: Decimal = DEFAULT_WEIGHT_TOLERANCE_PCT,
    tolerance_kg: Decimal = ZERO,
) -> Result[Decimal]:
    """packages x unit weight ≈ stated net weight within max(tolerance_kg, tolerance_pct %)."""
    _require_decimal(packages=packages, tolerance_pct=tolerance_pct, tolerance_kg=tolerance_kg)
    expected = packages * _kg(unit_net_weight)
    stated = _kg(stated_net)
    if not _within(stated, expected, tolerance_pct, tolerance_kg):
        return failed(
            ValidationCode.NET_WEIGHT_MISMATCH,
            expected,
            stated=_show(stated_net),
            packages=_fmt(packages),
            unit_weight=_show(unit_net_weight),
            expected=f"{_fmt_weight(expected)} KGM",
        )
    return passed(expected)


def check_vgm(
    vgm: Quantity,
    cargo_gross: Quantity,
    tare: Quantity,
    *,
    tolerance_kg: Decimal = ZERO,
) -> Result[Decimal]:
    """SOLAS VGM must cover cargo gross weight (incl. packing and dunnage) plus container tare.
    `tolerance_kg` allows for a weighing variance the carrier accepts. Returns cargo + tare."""
    _require_decimal(tolerance_kg=tolerance_kg)
    expected = _kg(cargo_gross) + _kg(tare)
    if _kg(vgm) + tolerance_kg < expected:
        return failed(
            ValidationCode.VGM_TOO_LOW,
            expected,
            vgm=_show(vgm),
            expected=f"{_fmt_weight(expected)} KGM",
        )
    return passed(expected)


def check_currency_consistency(currencies: Mapping[str, str]) -> Result[str]:
    """All documents (name -> currency code) use one currency. Returns that currency."""
    found = {c.strip().upper() for c in currencies.values() if c and c.strip()}
    if len(found) > 1:
        detail = ", ".join(
            f"{doc} {cur.strip().upper()}" for doc, cur in sorted(currencies.items())
        )
        return failed(ValidationCode.CURRENCY_MISMATCH, currencies=detail)
    return Result(value=next(iter(found)) if found else None)
