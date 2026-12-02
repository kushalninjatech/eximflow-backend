"""Export incentive and refund rates for a cost sheet, read from country-pack data (ADR 0138).

Pure: no I/O. A cost sheet asks for a programme (RoDTEP, duty drawback...) "from pack data" instead
of a typed rate. For every costed line this module looks up the rate the workspace's country pack
notifies for the line's national export code (`TariffData.incentive_rate`: longest code prefix in
force on the date, for the destination, scheme-wide adjustments applied) and decides whether the
sheet may apply it:

- `applied`: a verified rate (or an unverified one a person confirmed);
- `unverified`: the pack marks the figure as awaiting confirmation (a secondary source); it is
  shown with its source but never applied until a person confirms it;
- `no_code`: the product has no export code for the workspace's country;
- `no_rate`: the pack has no rate in force for that code, date and destination;
- `cap_unit`: the rate is capped per a unit the line's unit can't be converted to, so the cap
  can't be enforced; not applied (a capped rate applied without its cap could overstate income);
- `fx_missing`: the cap is in a currency the sheet has no exchange rate for; not applied.

Caps are converted to the line's own unit exactly (UN/ECE Rec 20 factors); the currency of a cap is
converted by the costing engine with the sheet's exchange rates.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.packs.tariff import RateResult, TariffData
from app.validators.units import IncompatibleUnitsError, convert


class RateStatus(StrEnum):
    APPLIED = "applied"
    UNVERIFIED = "unverified"
    NO_CODE = "no_code"
    NO_RATE = "no_rate"
    CAP_UNIT = "cap_unit"
    FX_MISSING = "fx_missing"


class CodeSource(StrEnum):
    # The product's export code for the workspace's country (ADR 0082 classifications).
    CLASSIFICATION = "classification"
    # The product's HS code (6 digits) when it has no national code.
    HS_CODE = "hs_code"
    # Typed on a calculator line.
    GIVEN = "given"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class LineFacts:
    """A costed line as the lookup sees it."""

    ref: str | None
    line_no: int
    quantity: Decimal
    unit: str
    tariff_code: str | None
    code_source: CodeSource


@dataclass(frozen=True, slots=True)
class LineRate:
    ref: str | None
    line_no: int
    tariff_code: str | None
    code_source: CodeSource
    status: RateStatus
    rate: RateResult | None
    # The cap per unit of the line's own unit, in `rate.cap_currency` (None without a cap).
    cap_per_line_unit: Decimal | None
    # True when a person confirmed an unverified rate for this sheet.
    confirmed: bool = False

    @property
    def applied(self) -> bool:
        return self.status is RateStatus.APPLIED


def _digits(code: str | None) -> str | None:
    if code is None:
        return None
    digits = "".join(ch for ch in code if ch.isdigit())
    return digits if len(digits) >= 2 else None


def _cap_in_line_unit(rate: RateResult, line_unit: str) -> Decimal | None:
    """The cap per one unit of the line, or raises when the units don't convert."""
    if rate.cap_amount is None or rate.cap_unit is None:
        return None
    # How many cap units one line unit is (e.g. 1 TNE = 1000 KGM).
    return rate.cap_amount * convert(Decimal(1), line_unit, rate.cap_unit)


def resolve_line_rates(
    programme: str,
    data: TariffData | None,
    lines: Sequence[LineFacts],
    *,
    on: date,
    destination: str | None,
    confirm_unverified: bool,
) -> tuple[LineRate, ...]:
    """The pack's rate of `programme` for every line, and whether the sheet may apply it."""
    out: list[LineRate] = []
    for line in lines:
        code = _digits(line.tariff_code)
        if code is None:
            out.append(
                LineRate(
                    line.ref, line.line_no, None, CodeSource.NONE, RateStatus.NO_CODE, None, None
                )
            )
            continue
        rate = (
            data.incentive_rate(programme, code, on, destination=destination)
            if data is not None
            else None
        )
        if rate is None:
            out.append(
                LineRate(
                    line.ref, line.line_no, code, line.code_source, RateStatus.NO_RATE, None, None
                )
            )
            continue
        try:
            cap = _cap_in_line_unit(rate, line.unit)
        except (IncompatibleUnitsError, ValueError):
            out.append(
                LineRate(
                    line.ref, line.line_no, code, line.code_source, RateStatus.CAP_UNIT, rate, None
                )
            )
            continue
        confirmed = not rate.verified and confirm_unverified
        status = RateStatus.APPLIED if rate.verified or confirmed else RateStatus.UNVERIFIED
        out.append(
            LineRate(
                line.ref,
                line.line_no,
                code,
                line.code_source,
                status,
                rate,
                cap,
                confirmed=confirmed,
            )
        )
    return tuple(out)


def without_fx(
    rates: Sequence[LineRate], have: set[str], sheet_currency: str
) -> tuple[LineRate, ...]:
    """Applied rates whose cap is in a currency with no exchange rate become `fx_missing`."""
    out: list[LineRate] = []
    for r in rates:
        currency = r.rate.cap_currency if r.rate is not None else None
        if (
            r.applied
            and r.cap_per_line_unit is not None
            and currency is not None
            and currency != sheet_currency
            and currency not in have
        ):
            out.append(
                LineRate(
                    r.ref,
                    r.line_no,
                    r.tariff_code,
                    r.code_source,
                    RateStatus.FX_MISSING,
                    r.rate,
                    r.cap_per_line_unit,
                    confirmed=r.confirmed,
                )
            )
        else:
            out.append(r)
    return tuple(out)
