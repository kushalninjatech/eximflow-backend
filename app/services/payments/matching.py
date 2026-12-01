"""Payment matching: incoming payment → suggested allocations to open invoices (ADR 0043).

Pure and deterministic, Decimal only (floats raise `TypeError`). Nothing here applies anything:
it returns ranked suggestions with a confidence and the reasons behind it; a person confirms, or
the service auto-applies only under the tenant's threshold.

Signals, in order of weight:
- amount: exact; short by no more than the bank-charges band ("short USD 45 · bank charges");
  partial; over (the excess stays unallocated on the payment as a credit);
- reference: an invoice reference (number, PI number, buyer PO, order or shipment ref) found in
  the remittance text or bank reference (punctuation-insensitive; a weaker match on the numeric
  tail of the invoice number);
- buyer: the payer is the invoice's customer (by party, or by normalised name);
- currency: same currency, or converted at a recorded FX rate for the value date.

One payment may settle several invoices of ONE customer when their sum matches (exactly or within
the band of the newest invoice, which then carries the charges). A duplicate bank reference caps
confidence and is flagged; a payment in another currency without a recorded rate is shown but
can't be allocated.
"""

from __future__ import annotations

import itertools
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.core.payment_constants import MatchKind, MatchReason
from app.rules.checks.normalize import alnum_upper, normalize_text
from app.services.payments.money import (
    ZERO,
    convert,
    convert_back,
    ensure_decimal,
    fmt,
    round_money,
)

RATE_SCALE = Decimal("0.00000001")
CONFIDENCE_SCALE = Decimal("0.0001")
MIN_REFERENCE_CHARS = 4
MIN_TAIL_DIGITS = 3

# Caps of the bank-charges band per currency (major units). Bank charges are roughly flat per
# intermediary, so the band is a percentage of the invoice capped at a typical charge.
DEFAULT_CHARGES_CAPS: Mapping[str, Decimal] = {
    "USD": Decimal(100),
    "EUR": Decimal(100),
    "GBP": Decimal(80),
    "CHF": Decimal(100),
    "CAD": Decimal(130),
    "AUD": Decimal(150),
    "SGD": Decimal(130),
    "AED": Decimal(370),
    "SAR": Decimal(375),
    "INR": Decimal(8500),
    "JPY": Decimal(15000),
    "CNY": Decimal(700),
}

_BASE: Mapping[MatchKind, Decimal] = {
    MatchKind.EXACT: Decimal("0.45"),
    MatchKind.BANK_CHARGES: Decimal("0.40"),
    MatchKind.MULTI_INVOICE: Decimal("0.35"),
    MatchKind.PARTIAL: Decimal("0.20"),
    MatchKind.OVERPAYMENT: Decimal("0.20"),
    MatchKind.CURRENCY_MISMATCH: Decimal("0.05"),
}
_KIND_RANK = {k: n for n, k in enumerate(_BASE)}
W_REFERENCE = Decimal("0.35")
W_REFERENCE_TAIL = Decimal("0.15")
W_BUYER = Decimal("0.15")
W_PAYER_NAME = Decimal("0.10")
W_OTHER_BUYER = Decimal("-0.25")
W_FX = Decimal("-0.05")
CAP_DUPLICATE = Decimal("0.30")
CAP_NO_RATE = Decimal("0.20")
MAX_CONFIDENCE = Decimal("0.99")


@dataclass(frozen=True)
class OpenInvoice:
    id: uuid.UUID
    ref: str
    customer_id: uuid.UUID
    customer_name: str
    currency: str
    outstanding: Decimal
    issue_date: date
    due_date: date
    # Other references a payer may quote: PI number, buyer PO, order and shipment refs.
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class IncomingPayment:
    id: uuid.UUID
    # What is still unallocated on the payment, in its currency.
    amount: Decimal
    currency: str
    value_date: date
    payer_party_id: uuid.UUID | None = None
    payer_name: str | None = None
    remitter_text: str | None = None
    bank_reference: str | None = None
    # Charges the banks reported deducting, in the payment currency.
    bank_charges: Decimal | None = None


@dataclass(frozen=True)
class FxRate:
    """1 `base` = `rate` `quote`, on `rate_date`."""

    base: str
    quote: str
    rate_date: date
    rate: Decimal
    id: uuid.UUID | None = None


@dataclass(frozen=True)
class MatchSettings:
    # The band is min(pct of the outstanding amount, the currency's cap when there is one).
    charges_tolerance_pct: Decimal = Decimal(5)
    charges_tolerance_abs: Mapping[str, Decimal] = field(
        default_factory=lambda: dict(DEFAULT_CHARGES_CAPS)
    )
    max_invoices: int = 4
    max_candidates: int = 12
    fx_max_age_days: int = 7
    max_suggestions: int = 5


@dataclass(frozen=True)
class AllocationLine:
    invoice_id: uuid.UUID
    invoice_ref: str
    # Applied from the payment, in the payment currency.
    amount: Decimal
    # Settles the invoice, in the invoice currency.
    invoice_amount: Decimal
    # Shortfall accepted as bank charges, in the invoice currency.
    bank_charges: Decimal = ZERO
    fx_rate: Decimal | None = None
    fx_rate_date: date | None = None
    fx_rate_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Reason:
    code: MatchReason
    params: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Suggestion:
    kind: MatchKind
    lines: tuple[AllocationLine, ...]
    confidence: Decimal
    reasons: tuple[Reason, ...]
    # Left on the payment after these lines, in the payment currency.
    unallocated: Decimal
    allocatable: bool = True
    warnings: tuple[MatchReason, ...] = ()


# ---------------------------------------------------------------- helpers


def charges_band(outstanding: Decimal, currency: str, settings: MatchSettings) -> Decimal:
    """The shortfall that may be accepted as bank charges on an invoice."""
    pct = ensure_decimal(outstanding) * settings.charges_tolerance_pct / 100
    cap = settings.charges_tolerance_abs.get(currency)
    band = pct if cap is None else min(pct, cap)
    return round_money(max(band, ZERO), currency)


def find_rate(
    rates: Iterable[FxRate], base: str, quote: str, on: date, *, max_age_days: int
) -> FxRate | None:
    """The most recent rate base→quote on or before `on` and at most `max_age_days` old. An
    inverse rate (quote→base) is used as 1/rate when no direct one exists."""
    oldest = on - timedelta(days=max_age_days)
    direct: list[FxRate] = []
    inverse: list[FxRate] = []
    for r in rates:
        if not oldest <= r.rate_date <= on or ensure_decimal(r.rate) <= 0:
            continue
        if (r.base, r.quote) == (base, quote):
            direct.append(r)
        elif (r.base, r.quote) == (quote, base):
            inverse.append(r)
    if direct:
        return max(direct, key=lambda r: r.rate_date)
    if inverse:
        r = max(inverse, key=lambda r: r.rate_date)
        return FxRate(base, quote, r.rate_date, (1 / r.rate).quantize(RATE_SCALE), r.id)
    return None


def _payment_text(p: IncomingPayment) -> str:
    return " ".join(t for t in (p.remitter_text, p.bank_reference, p.payer_name) if t)


@dataclass(frozen=True)
class _Signals:
    reference: Reason | None
    reference_weight: Decimal
    buyer: Reason | None
    buyer_weight: Decimal

    @property
    def any(self) -> bool:
        return self.reference is not None or self.buyer_weight > 0


def _reference_signal(invoice: OpenInvoice, text: str) -> tuple[Reason | None, Decimal]:
    if not text:
        return None, ZERO
    flat = alnum_upper(text)
    for ref in (invoice.ref, *invoice.references):
        norm = alnum_upper(ref)
        if len(norm) >= MIN_REFERENCE_CHARS and norm in flat:
            return Reason(MatchReason.REFERENCE_MATCH, {"reference": ref}), W_REFERENCE
    tail = re.search(r"(\d+)\D*$", invoice.ref)
    if tail and len(tail[1]) >= MIN_TAIL_DIGITS and tail[1] in re.findall(r"\d+", text):
        return Reason(MatchReason.REFERENCE_MATCH, {"reference": invoice.ref}), W_REFERENCE_TAIL
    return None, ZERO


def _names_match(a: str, b: str) -> bool:
    ta = set(normalize_text(a, drop_legal_form=True).split())
    tb = set(normalize_text(b, drop_legal_form=True).split())
    if not ta or not tb:
        return False
    shared = ta & tb
    return len(shared) >= min(2, len(ta), len(tb)) and len(shared) / min(len(ta), len(tb)) >= 0.8


def _buyer_signal(invoice: OpenInvoice, p: IncomingPayment) -> tuple[Reason | None, Decimal]:
    if p.payer_party_id is not None:
        if p.payer_party_id == invoice.customer_id:
            return Reason(MatchReason.BUYER_MATCH, {"buyer": invoice.customer_name}), W_BUYER
        return Reason(MatchReason.OTHER_BUYER, {"buyer": invoice.customer_name}), W_OTHER_BUYER
    if p.payer_name and _names_match(p.payer_name, invoice.customer_name):
        return Reason(MatchReason.PAYER_NAME_MATCH, {"buyer": invoice.customer_name}), W_PAYER_NAME
    return None, ZERO


def _signals(invoice: OpenInvoice, p: IncomingPayment, text: str) -> _Signals:
    ref, ref_w = _reference_signal(invoice, text)
    buyer, buyer_w = _buyer_signal(invoice, p)
    return _Signals(ref, ref_w, buyer, buyer_w)


def _confidence(base: Decimal, *weights: Decimal, cap: Decimal = MAX_CONFIDENCE) -> Decimal:
    value = base + sum(weights, ZERO)
    return min(max(value, ZERO), cap, MAX_CONFIDENCE).quantize(CONFIDENCE_SCALE)


# ---------------------------------------------------------------- single invoice


@dataclass(frozen=True)
class _Converted:
    available: Decimal  # payment amount in the invoice currency
    reported_charges: Decimal  # reported bank charges in the invoice currency
    rate: FxRate | None


def _convert(
    p: IncomingPayment, currency: str, rates: Sequence[FxRate], s: MatchSettings
) -> _Converted | None:
    charges = ensure_decimal(p.bank_charges) if p.bank_charges is not None else ZERO
    if p.currency == currency:
        return _Converted(p.amount, charges, None)
    rate = find_rate(rates, p.currency, currency, p.value_date, max_age_days=s.fx_max_age_days)
    if rate is None:
        return None
    return _Converted(
        convert(p.amount, rate.rate, currency), convert(charges, rate.rate, currency), rate
    )


def _line(
    invoice: OpenInvoice,
    amount: Decimal,
    invoice_amount: Decimal,
    charges: Decimal,
    rate: FxRate | None,
) -> AllocationLine:
    return AllocationLine(
        invoice_id=invoice.id,
        invoice_ref=invoice.ref,
        amount=amount,
        invoice_amount=invoice_amount,
        bank_charges=charges,
        fx_rate=rate.rate if rate else None,
        fx_rate_date=rate.rate_date if rate else None,
        fx_rate_id=rate.id if rate else None,
    )


def _single(
    p: IncomingPayment,
    invoice: OpenInvoice,
    signals: _Signals,
    rates: Sequence[FxRate],
    s: MatchSettings,
    duplicate: bool,
) -> Suggestion | None:
    reasons = [r for r in (signals.reference, signals.buyer) if r is not None]
    cap = CAP_DUPLICATE if duplicate else MAX_CONFIDENCE
    warnings = (MatchReason.DUPLICATE_REFERENCE,) if duplicate else ()
    conv = _convert(p, invoice.currency, rates, s)
    if conv is None:
        if signals.reference is None and signals.buyer_weight <= 0:
            return None
        return Suggestion(
            kind=MatchKind.CURRENCY_MISMATCH,
            lines=(),
            confidence=_confidence(
                _BASE[MatchKind.CURRENCY_MISMATCH],
                signals.reference_weight,
                signals.buyer_weight,
                cap=min(cap, CAP_NO_RATE),
            ),
            reasons=(
                Reason(MatchReason.NO_FX_RATE, {"from": p.currency, "to": invoice.currency}),
                *reasons,
            ),
            unallocated=p.amount,
            allocatable=False,
            warnings=warnings,
        )
    cur = invoice.currency
    diff = invoice.outstanding - conv.available
    band = max(charges_band(invoice.outstanding, cur, s), conv.reported_charges)
    amount, unallocated = p.amount, ZERO
    if diff == 0:
        kind, charges, settled = MatchKind.EXACT, ZERO, invoice.outstanding
        reasons.insert(0, Reason(MatchReason.AMOUNT_EXACT))
    elif 0 < diff <= band and diff < invoice.outstanding:
        kind, charges, settled = MatchKind.BANK_CHARGES, diff, conv.available
        reasons.insert(0, Reason(MatchReason.SHORT_BANK_CHARGES, {"shortfall": fmt(diff, cur)}))
    elif diff > 0:
        kind, charges, settled = MatchKind.PARTIAL, ZERO, conv.available
        reasons.insert(0, Reason(MatchReason.PARTIAL_PAYMENT, {"remaining": fmt(diff, cur)}))
    else:
        kind, charges, settled = MatchKind.OVERPAYMENT, ZERO, invoice.outstanding
        if conv.rate is not None:
            amount = min(convert_back(settled, conv.rate.rate, p.currency), p.amount)
        else:
            amount = settled
        unallocated = p.amount - amount
        excess = fmt(unallocated, p.currency)
        reasons.insert(0, Reason(MatchReason.OVERPAYMENT, {"excess": excess}))
    if settled <= 0:
        return None
    if kind in (MatchKind.PARTIAL, MatchKind.OVERPAYMENT) and not signals.any:
        return None
    if signals.reference is None and signals.buyer_weight < 0:
        return None  # another buyer's money with nothing pointing at this invoice
    weights = [signals.reference_weight, signals.buyer_weight]
    if conv.rate is not None:
        weights.append(W_FX)
        reasons.append(
            Reason(
                MatchReason.FX_CONVERTED,
                {"rate": f"{conv.rate.rate.normalize():f}", "from": p.currency, "to": cur},
            )
        )
    return Suggestion(
        kind=kind,
        lines=(_line(invoice, amount, settled, charges, conv.rate),),
        confidence=_confidence(_BASE[kind], *weights, cap=cap),
        reasons=tuple(reasons),
        unallocated=unallocated,
        warnings=warnings,
    )


# ---------------------------------------------------------------- several invoices


def _multi(
    p: IncomingPayment,
    invoices: Sequence[tuple[OpenInvoice, _Signals]],
    rates: Sequence[FxRate],
    s: MatchSettings,
    duplicate: bool,
) -> list[Suggestion]:
    """Combinations of one customer's invoices (one currency) whose sum the payment settles."""
    groups: dict[tuple[uuid.UUID, str], list[tuple[OpenInvoice, _Signals]]] = {}
    for invoice, sig in invoices:
        if sig.reference is not None or sig.buyer_weight > 0:
            groups.setdefault((invoice.customer_id, invoice.currency), []).append((invoice, sig))
    found: list[Suggestion] = []
    for (_, currency), members in groups.items():
        if len(members) < 2:
            continue
        conv = _convert(p, currency, rates, s)
        if conv is None:
            continue
        # Referenced invoices first, then the oldest due.
        members.sort(key=lambda m: (m[1].reference is None, m[0].due_date, m[0].ref))
        pool = members[: s.max_candidates]
        for size in range(2, min(s.max_invoices, len(pool)) + 1):
            for combo in itertools.combinations(pool, size):
                suggestion = _combo(p, combo, conv, s, duplicate)
                if suggestion is not None:
                    found.append(suggestion)
    found.sort(key=_rank)
    return found[: s.max_suggestions]


def _combo(
    p: IncomingPayment,
    combo: Sequence[tuple[OpenInvoice, _Signals]],
    conv: _Converted,
    s: MatchSettings,
    duplicate: bool,
) -> Suggestion | None:
    ordered = sorted(combo, key=lambda m: (m[0].due_date, m[0].ref))
    newest = ordered[-1][0]
    currency = newest.currency
    total = sum((m[0].outstanding for m in ordered), ZERO)
    diff = total - conv.available
    band = max(charges_band(newest.outstanding, currency, s), conv.reported_charges)
    if diff < 0 or diff > band or diff >= newest.outstanding:
        return None
    lines: list[AllocationLine] = []
    remaining = p.amount
    for n, (invoice, _) in enumerate(ordered):
        last = n == len(ordered) - 1
        charges = diff if last else ZERO
        settled = invoice.outstanding - charges
        if last:
            amount = remaining
        elif conv.rate is not None:
            amount = convert_back(settled, conv.rate.rate, p.currency)
        else:
            amount = settled
        if amount <= 0:
            return None
        remaining -= amount
        lines.append(_line(invoice, amount, settled, charges, conv.rate))
    refs = [m[1].reference_weight for m in ordered]
    ref_weight = min(refs)  # every invoice must be pointed at for the full weight
    buyer_weight = min(m[1].buyer_weight for m in ordered)
    reasons = [Reason(MatchReason.SEVERAL_INVOICES, {"count": str(len(ordered))})]
    if diff > 0:
        reasons.append(Reason(MatchReason.SHORT_BANK_CHARGES, {"shortfall": fmt(diff, currency)}))
    else:
        reasons.append(Reason(MatchReason.AMOUNT_EXACT))
    reasons.extend(m[1].reference for m in ordered if m[1].reference is not None)
    buyer = ordered[0][1].buyer
    if buyer is not None and buyer_weight > 0:
        reasons.append(buyer)
    weights = [ref_weight, max(buyer_weight, ZERO)]
    if conv.rate is not None:
        weights.append(W_FX)
        reasons.append(Reason(MatchReason.FX_CONVERTED, {"from": p.currency, "to": currency}))
    return Suggestion(
        kind=MatchKind.MULTI_INVOICE,
        lines=tuple(lines),
        confidence=_confidence(
            _BASE[MatchKind.MULTI_INVOICE],
            *weights,
            cap=CAP_DUPLICATE if duplicate else MAX_CONFIDENCE,
        ),
        reasons=tuple(reasons),
        unallocated=ZERO,
        warnings=(MatchReason.DUPLICATE_REFERENCE,) if duplicate else (),
    )


# ---------------------------------------------------------------- entry point


def _rank(s: Suggestion) -> tuple[Decimal, int, int, str]:
    first = s.lines[0].invoice_ref if s.lines else ""
    return (-s.confidence, _KIND_RANK[s.kind], len(s.lines), first)


def suggest(
    payment: IncomingPayment,
    invoices: Sequence[OpenInvoice],
    *,
    fx_rates: Sequence[FxRate] = (),
    duplicate_reference: bool = False,
    settings: MatchSettings | None = None,
) -> list[Suggestion]:
    """Ranked allocation suggestions for `payment` (best first, at most `max_suggestions`)."""
    s = settings or MatchSettings()
    ensure_decimal(payment.amount)
    if payment.bank_charges is not None:
        ensure_decimal(payment.bank_charges)
    if payment.amount <= 0:
        return []
    text = _payment_text(payment)
    scored = [(i, _signals(i, payment, text)) for i in invoices if i.outstanding > 0]
    found: list[Suggestion] = []
    for invoice, sig in scored:
        single = _single(payment, invoice, sig, fx_rates, s, duplicate_reference)
        if single is not None:
            found.append(single)
    found.extend(_multi(payment, scored, fx_rates, s, duplicate_reference))
    found.sort(key=_rank)
    return found[: s.max_suggestions]
