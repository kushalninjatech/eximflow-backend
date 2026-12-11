"""The import levy formula (#93, BM-114): customs value per line on the pack's basis, then every
levy of the pack in order. Pure: `Decimal` in, `Decimal` out, no database, no clock.

Money is rounded half-up to the currency's minor units (ISO 4217), per line; totals are sums of
the rounded line amounts. Rates are percentages (10 = 10 %). A rule problem raises `DutyError`
with a stable `code` that the service turns into a 422.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from app.core.constants import DutySource
from app.packs.facts import CustomsValueRule, FactStatus, ValueBasis, levy_base
from app.validators.arithmetic import round_money

HUNDRED = Decimal(100)
STORED = Decimal("0.0001")  # NUMERIC(18,4) / NUMERIC(9,4)
MAX_RATE = Decimal(1000)  # a percentage; ad valorem rates above 100 exist (alcohol, tobacco)


class DutyError(Exception):
    """A business-rule failure; `code` is the API error code, `params` fill its message."""

    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def stored(value: Decimal) -> Decimal:
    """The 4-decimal value the database keeps."""
    return value.quantize(STORED, rounding=ROUND_HALF_UP)


def additions_needed(pack: ValueBasis, declared: str | None) -> tuple[str, ...]:
    """What the declaration must add to its declared value to reach the pack's basis."""
    if declared is None or declared == pack.value:
        return ()
    if pack is ValueBasis.CIF:
        if declared == ValueBasis.FOB.value:
            return ("freight", "insurance")
        if declared == ValueBasis.CFR.value:
            return ("insurance",)
    if pack is ValueBasis.CFR and declared == ValueBasis.FOB.value:
        return ("freight",)
    return ()


def apportion(total: Decimal, weights: Sequence[Decimal], currency: str) -> list[Decimal]:
    """Split `total` over the lines by weight, each share rounded to the minor unit; the last line
    takes the remainder so the shares add up exactly."""
    if not weights:
        return []
    out: list[Decimal] = []
    weight_sum = sum(weights, Decimal(0))
    if weight_sum > 0:
        for weight in weights[:-1]:
            out.append(round_money(total * weight / weight_sum, currency))
    else:
        out.extend(Decimal(0) for _ in weights[:-1])
    out.append(total - sum(out, Decimal(0)))
    return out


def customs_values(declared: Sequence[Decimal], additions: Decimal, currency: str) -> list[Decimal]:
    """Each line's value (in the base currency) plus its share of the additions, by value."""
    shares = apportion(additions, declared, currency)
    return [value + share for value, share in zip(declared, shares, strict=True)]


@dataclass(frozen=True, slots=True)
class LineInput:
    line_id: UUID
    line_no: int
    customs_value: Decimal
    # The tariff or broker rates the person entered, by levy code (percentages).
    levy_rates: Mapping[str, object]
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class ComputedLevy:
    levy_code: str
    levy_name: str
    position: int
    base_amount: Decimal
    rate: Decimal | None
    amount: Decimal
    recoverable: bool | None
    source: DutySource
    fact_status: FactStatus


@dataclass(frozen=True, slots=True)
class ComputedLine:
    line_id: UUID
    line_no: int
    customs_value: Decimal
    levies: list[ComputedLevy]


def _entered_rate(line: LineInput, code: str, name: str) -> Decimal:
    raw = line.levy_rates.get(code)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise DutyError("levy_rate_missing", line_no=line.line_no, levy=code, name=name)
    try:
        rate = Decimal(str(raw).strip())
    except InvalidOperation:
        raise DutyError("levy_rate_invalid", line_no=line.line_no, levy=code) from None
    if isinstance(raw, bool) or not rate.is_finite() or rate < 0 or rate > MAX_RATE:
        raise DutyError("levy_rate_invalid", line_no=line.line_no, levy=code)
    return rate.quantize(STORED, rounding=ROUND_HALF_UP)


def compute_levies(
    rule: CustomsValueRule,
    currency: str,
    lines: Sequence[LineInput],
    overrides: Mapping[tuple[UUID, str], Decimal],
    *,
    export_country: str | None,
) -> list[ComputedLine]:
    """Every levy of `rule`, in order, on every line. A levy's base is the sum of its components
    (`levy_base`: the line's customs value, an uplift where the pack has one, earlier levy
    amounts). A person's override replaces the amount and feeds later levies' bases."""
    out: list[ComputedLine] = []
    for line in lines:
        earlier: dict[str, Decimal] = {}
        levies: list[ComputedLevy] = []
        for position, levy in enumerate(rule.levies, start=1):
            base = levy_base(
                levy,
                customs_value=line.customs_value,
                earlier=earlier,
                origin=line.origin,
                export_country=export_country,
            )
            override = overrides.get((line.line_id, levy.code))
            rate: Decimal | None
            if override is not None:
                amount, rate, source = override, None, DutySource.ENTERED
            else:
                rate = (
                    stored(levy.rate)
                    if levy.rate is not None
                    else _entered_rate(line, levy.code, levy.name)
                )
                amount = round_money(base * rate / HUNDRED, currency)
                source = DutySource.PACK
            earlier[levy.code] = amount
            levies.append(
                ComputedLevy(
                    levy_code=levy.code,
                    levy_name=levy.name,
                    position=position,
                    base_amount=stored(base),
                    rate=rate,
                    amount=amount,
                    recoverable=levy.recoverable,
                    source=source,
                    fact_status=levy.status,
                )
            )
        out.append(ComputedLine(line.line_id, line.line_no, line.customs_value, levies))
    return out
