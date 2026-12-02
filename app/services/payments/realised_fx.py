"""Realised FX gain or loss of one allocation (ADR 0123). Pure, Decimal only.

    booked_base   = invoice_amount x booked rate     (1 invoice currency in base, on the invoice)
    realised_base = amount x realised rate           (1 receipt currency in base, on the receipt)
    gain          = realised_base - booked_base      (negative: a loss)

Each base figure is rounded once, half up, to the base currency's minor unit. An amount already in
the base currency is used as it is. An application of an advance has no gain or loss: the part of
the sale it covers is fixed at the advance's rate (IAS 21 / IFRIC 22), so both sides use the
receipt's rate.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core.money_constants import FxRateBasis, RealisedFxKind, RealisedFxStatus
from app.core.payment_constants import FxRateSource
from app.services.payments.ageing import RateRow, report_rate
from app.services.payments.money import ZERO, convert, ensure_decimal, round_money

ONE = Decimal(1)


@dataclass(frozen=True)
class BaseRate:
    """1 `currency` = `rate` `base`, dated `rate_date`, and where it came from."""

    currency: str
    base: str
    rate: Decimal
    rate_date: date
    basis: FxRateBasis
    source: FxRateSource | None = None
    fx_rate_id: uuid.UUID | None = None
    inverse: bool = False


def unit_rate(currency: str, on: date) -> BaseRate:
    return BaseRate(currency, currency, ONE, on, FxRateBasis.BASE)


def table_rate(rows: Iterable[RateRow], currency: str, base: str, on: date) -> BaseRate | None:
    """The ADR 0103 rule: the most recent live rate on or before `on`, at most 31 days old,
    direct or inverse; on one date `reference` > `bank` > `manual`."""
    found = report_rate(rows, currency, base, on)
    if found is None:
        return None
    return BaseRate(
        currency,
        base,
        found.rate,
        found.rate_date,
        FxRateBasis.RATE_TABLE,
        found.source,
        found.fx_rate_id,
        found.inverse,
    )


@dataclass(frozen=True)
class StoredRate:
    """The rate copied onto an invoice when it was issued (all None when there is none)."""

    rate: Decimal | None
    rate_date: date | None
    source: str | None
    fx_rate_id: uuid.UUID | None
    base: str | None


def booked_rate(
    *,
    currency: str,
    issue_date: date,
    base: str,
    stored: StoredRate,
    rows: Iterable[RateRow],
) -> BaseRate | None:
    """The invoice's rate to the base currency: 1 in the base currency, else the copy taken at
    issue, else looked up on the issue date (an invoice issued before any rate existed)."""
    if currency == base:
        return unit_rate(currency, issue_date)
    if stored.rate is not None and stored.rate_date is not None and stored.base == base:
        return BaseRate(
            currency,
            base,
            stored.rate,
            stored.rate_date,
            FxRateBasis.STORED,
            FxRateSource(stored.source) if stored.source else None,
            stored.fx_rate_id,
        )
    return table_rate(rows, currency, base, issue_date)


def realised_rate(
    *,
    currency: str,
    value_date: date,
    base: str,
    converted_currency: str | None,
    converted_rate: Decimal | None,
    converted_on: date | None,
    rows: Iterable[RateRow],
) -> BaseRate | None:
    """The receipt's rate to the base currency: 1 in the base currency; the bank's own rate when
    it credited the receipt in the base currency; else the recorded rate on the value date."""
    if currency == base:
        return unit_rate(currency, value_date)
    if converted_currency == base and converted_rate is not None and converted_rate > 0:
        return BaseRate(
            currency,
            base,
            converted_rate,
            converted_on or value_date,
            FxRateBasis.BANK_CONVERSION,
        )
    return table_rate(rows, currency, base, value_date)


def has_fx(invoice_currency: str, payment_currency: str, base: str) -> bool:
    """False only when invoice, receipt and base are one currency."""
    return not (invoice_currency == payment_currency == base)


def to_base(amount: Decimal, currency: str, base: str, rate: BaseRate) -> Decimal:
    """`amount` in the base currency, rounded once (as it is when already in the base)."""
    if currency == base:
        return round_money(amount, base)
    return convert(amount, rate.rate, base)


@dataclass(frozen=True)
class FxResult:
    booked_base: Decimal | None
    realised_base: Decimal | None
    gain: Decimal | None
    status: RealisedFxStatus


def realise(
    *,
    kind: RealisedFxKind,
    invoice_amount: Decimal,
    invoice_currency: str,
    amount: Decimal,
    payment_currency: str,
    base: str,
    booked: BaseRate | None,
    realised: BaseRate | None,
) -> FxResult:
    ensure_decimal(invoice_amount)
    ensure_decimal(amount)
    if kind is RealisedFxKind.ADVANCE:
        value = None if realised is None else to_base(amount, payment_currency, base, realised)
        return FxResult(value, value, round_money(ZERO, base), RealisedFxStatus.COMPUTED)
    booked_base = (
        None if booked is None else to_base(invoice_amount, invoice_currency, base, booked)
    )
    realised_base = None if realised is None else to_base(amount, payment_currency, base, realised)
    if booked_base is None:
        return FxResult(None, realised_base, None, RealisedFxStatus.BOOKED_RATE_MISSING)
    if realised_base is None:
        return FxResult(booked_base, None, None, RealisedFxStatus.REALISED_RATE_MISSING)
    return FxResult(
        booked_base, realised_base, realised_base - booked_base, RealisedFxStatus.COMPUTED
    )


@dataclass(frozen=True)
class FxTotals:
    net: Decimal
    gains: Decimal
    losses: Decimal
    count: int
    missing: int


def totals(results: Iterable[FxResult], base: str) -> FxTotals:
    """Gains, losses (as a positive number) and net of the computed results; how many are still
    missing a rate. Sums of figures already rounded, so no further rounding."""
    gains = losses = round_money(ZERO, base)
    count = missing = 0
    for r in results:
        count += 1
        if r.gain is None:
            missing += 1
        elif r.gain > 0:
            gains += r.gain
        elif r.gain < 0:
            losses -= r.gain
    return FxTotals(gains - losses, gains, losses, count, missing)
