"""The origin check (ADR 0287): pass or fail for one product under one agreement, and why.

Pure and deterministic (hard rule 6): the same agreement, HS code, price and inputs always give the
same result. All values are in the worksheet's price currency (the service refuses mixed
currencies).

- Inputs whose origin is a party or a cumulation country count as originating; an unknown origin
  counts as non-originating.
- CC / CTH / CTSH: every non-originating input must sit in another chapter (2 digits), heading (4)
  or subheading (6) than the product. De minimis: when the inputs that fail are worth at most
  `de_minimis_pct` % of the price together, they pass (equal passes).
- RVC build-down = (price - non-originating value) / price x 100; build-up = originating value /
  price x 100; `both` takes the better of the two. At least the threshold passes (equal passes).
  The percentage is compared exactly and shown rounded down to 2 decimals, so it never shows a
  pass that isn't one.
- WO: no non-originating input at all (de minimis doesn't apply).
- CTH_OR_RVC: passes on either.
- Price basis (#739): a basis the agreement doesn't accept raises `PriceBasisNotAcceptedError`; on
  an FOB price the agreement's `fob_rvc_uplift_pct` is added to every RVC threshold (at most 100).
  De minimis is not adjusted.
- Textile carve-out (#944): a product in one of the agreement's `de_minimis_excluded_chapters` gets
  no value de minimis (the agreement gives it weight tolerances, which aren't applied), so every
  non-originating input must make the shift; `de_minimis_pct` shows the 0 applied.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.core import copy
from app.rules.origin.model import (
    Agreement,
    InputFinding,
    MaterialInput,
    OriginResult,
    OriginRule,
    OriginStatus,
    PriceBasis,
    RvcMethod,
    expand,
)

_CENT = Decimal("0.01")
_HUNDRED = Decimal(100)
# Digits compared by each tariff-shift rule.
SHIFT_DIGITS: dict[OriginRule, int] = {
    OriginRule.CC: 2,
    OriginRule.CTH: 4,
    OriginRule.CTSH: 6,
    OriginRule.CTH_OR_RVC: 4,
}
_LEVEL_KEY = {2: "level_chapter", 4: "level_heading", 6: "level_subheading"}


class NoRuleError(ValueError):
    """The agreement has no product-specific rule for the HS code."""

    def __init__(self, agreement: str, hs_code: str) -> None:
        super().__init__(f"{agreement}: no product-specific rule for HS {hs_code}")
        self.agreement = agreement
        self.hs_code = hs_code


class PriceBasisNotAcceptedError(ValueError):
    """The agreement doesn't measure value on the worksheet's price basis."""

    def __init__(self, agreement: str, basis: PriceBasis) -> None:
        super().__init__(f"{agreement}: price basis {basis.value} not accepted")
        self.agreement = agreement
        self.basis = basis


def plain(value: Decimal) -> str:
    """`40` for 40.0000, `40.5` for 40.5000: thresholds as people write them."""
    text = format(value.normalize(), "f")
    return "0" if text in ("-0", "") else text


def pct_down(value: Decimal) -> str:
    """Two decimals, rounded down: a share shown never exceeds the real one."""
    return format(value.quantize(_CENT, rounding=ROUND_FLOOR), "f")


def pct_up(value: Decimal) -> str:
    """Two decimals, rounded up: a cost share shown is never below the real one."""
    return format(value.quantize(_CENT, rounding=ROUND_CEILING), "f")


def dotted(hs: str) -> str:
    """`2905` for a heading, `2905.11` for a subheading."""
    return hs if len(hs) <= 4 else f"{hs[:4]}.{hs[4:]}"


def rvc(
    method: RvcMethod, *, price: Decimal, originating: Decimal, non_originating: Decimal
) -> Decimal:
    """Regional value content in % (exact) by one method (`both` is resolved by the caller)."""
    if method is RvcMethod.BUILD_UP:
        return originating * _HUNDRED / price
    return (price - non_originating) * _HUNDRED / price


def _origin_note(
    country: str | None, parties: frozenset[str], cumulation: frozenset[str]
) -> tuple[bool, str]:
    t = copy.ORIGIN_RESULT
    if country is None:
        return False, t["origin_unknown"]
    if country in parties:
        return True, t["originating_party"].format(country=country)
    if country in cumulation:
        return True, t["originating_cumulation"].format(country=country)
    return False, t["non_originating"].format(country=country)


def _shift(digits: int, product_hs: str, item: MaterialInput) -> tuple[bool, str]:
    t = copy.ORIGIN_RESULT
    level = t[_LEVEL_KEY[digits]]
    if len(item.hs_code) < digits or len(product_hs) < digits:
        return False, t["too_short"].format(level=level)
    source, target = dotted(item.hs_code[:digits]), dotted(product_hs[:digits])
    if source != target:
        return True, t["shift"].format(level=level, source=source, target=target)
    return False, t["no_shift"].format(level=level, source=source, target=target)


def evaluate(
    agreement: Agreement,
    *,
    hs_code: str,
    price: Decimal,
    inputs: Sequence[MaterialInput],
    price_basis: PriceBasis = PriceBasis.EXW,
) -> OriginResult:
    """Check `hs_code` (digits) priced at `price` (> 0, on `price_basis`) with `inputs` under
    `agreement`."""
    if price <= 0:
        raise ValueError("price must be positive")
    if price_basis not in agreement.price_bases:
        raise PriceBasisNotAcceptedError(agreement.code, price_basis)
    psr = agreement.rule_for(hs_code)
    if psr is None:
        raise NoRuleError(agreement.code, hs_code)
    t = copy.ORIGIN_RESULT
    parties = expand(agreement.parties)
    cumulation = expand(agreement.cumulation) - parties
    rule = psr.rule
    digits = SHIFT_DIGITS.get(rule)
    # The value tolerance this product gets: 0 in a chapter the agreement excludes (#944).
    limit = agreement.de_minimis_for(hs_code)
    excluded = hs_code[:2] in agreement.de_minimis_excluded_chapters

    findings: list[InputFinding] = []
    originating_value = non_originating_value = Decimal(0)
    failing: list[int] = []
    for index, item in enumerate(inputs):
        originating, note = _origin_note(item.origin, parties, cumulation)
        shift_ok: bool | None = None
        if originating:
            originating_value += item.value
        else:
            non_originating_value += item.value
            if digits is not None:
                shift_ok, shift_note = _shift(digits, hs_code, item)
                note = f"{note}; {shift_note}"
                if not shift_ok:
                    failing.append(index)
            elif rule is OriginRule.WO:
                note = t["not_wholly_obtained"].format(note=note)
        findings.append(
            InputFinding(index=index, originating=originating, shift_ok=shift_ok, note=note)
        )

    sentences: list[str] = []
    checks: list[bool] = []
    tariff_shift_ok: bool | None = None
    de_minimis_used = False
    if digits is not None:
        level = t[_LEVEL_KEY[digits]]
        failing_value = sum((inputs[i].value for i in failing), Decimal(0))
        share = failing_value * _HUNDRED / price
        if not failing:
            tariff_shift_ok = True
            sentences.append(t["shift_all"].format(level=level))
        elif not excluded and share <= limit:
            tariff_shift_ok = de_minimis_used = True
            for i in failing:
                findings[i] = findings[i].model_copy(
                    update={
                        "de_minimis": True,
                        "note": t["within_de_minimis"].format(note=findings[i].note),
                    }
                )
            sentences.append(
                t["shift_de_minimis"].format(
                    count=len(failing),
                    level=level,
                    pct=pct_up(share),
                    limit=plain(limit),
                )
            )
        else:
            tariff_shift_ok = False
            if excluded:
                # No value tolerance at all (even for inputs worth 0): say why instead of a limit.
                sentences.append(
                    t["shift_failed_excluded"].format(
                        count=len(failing), level=level, pct=pct_up(share)
                    )
                )
                sentences.append(
                    t["de_minimis_excluded"].format(
                        agreement=agreement.name, chapter=hs_code[:2], level=level
                    )
                )
            else:
                sentences.append(
                    t["shift_failed"].format(
                        count=len(failing),
                        level=level,
                        pct=pct_up(share),
                        limit=plain(limit),
                    )
                )
        checks.append(tariff_shift_ok)

    rvc_text: str | None = None
    method_used: RvcMethod | None = None
    threshold: str | None = None
    if psr.rvc_pct is not None:
        value, method_used = _best_rvc(
            agreement.rvc_method,
            price=price,
            originating=originating_value,
            non_originating=non_originating_value,
        )
        effective = psr.rvc_pct
        uplift = agreement.fob_rvc_uplift_pct
        if price_basis == PriceBasis.FOB and uplift > 0:
            effective = min(_HUNDRED, psr.rvc_pct + uplift)
            sentences.append(
                t["fob_uplift"].format(uplift=plain(uplift), threshold=plain(effective))
            )
        met = value >= effective
        rvc_text, threshold = pct_down(value), plain(effective)
        sentences.append(
            t["rvc_met" if met else "rvc_short"].format(
                rvc=rvc_text, method=t[method_used.value], threshold=threshold
            )
        )
        checks.append(met)

    if rule is OriginRule.WO:
        outside = sum(1 for f in findings if not f.originating)
        checks.append(outside == 0)
        sentences.append(t["wo_met"] if outside == 0 else t["wo_failed"].format(count=outside))

    # CTH_OR_RVC passes on either check; every other rule has exactly one.
    passed = any(checks)
    status = OriginStatus.PASS if passed else OriginStatus.FAIL
    head = t[status.value].format(
        rule=copy.ORIGIN_RULE_LABELS[rule.value], agreement=agreement.name, prefix=psr.hs_prefix
    )
    return OriginResult(
        status=status,
        rule=rule,
        hs_prefix=psr.hs_prefix,
        rvc_pct=rvc_text,
        rvc_method=method_used,
        threshold_pct=threshold,
        tariff_shift_ok=tariff_shift_ok,
        de_minimis_used=de_minimis_used,
        de_minimis_pct=plain(limit),
        non_originating_value=plain(non_originating_value),
        originating_value=plain(originating_value),
        inputs=findings,
        explanation=" ".join([head, *sentences]),
    )


def _best_rvc(
    method: RvcMethod, *, price: Decimal, originating: Decimal, non_originating: Decimal
) -> tuple[Decimal, RvcMethod]:
    """The value content by the agreement's method; with `both`, the better one (build-down on
    a tie)."""
    kw = {"price": price, "originating": originating, "non_originating": non_originating}
    if method is not RvcMethod.BOTH:
        return rvc(method, **kw), method
    down = rvc(RvcMethod.BUILD_DOWN, **kw)
    up = rvc(RvcMethod.BUILD_UP, **kw)
    return (up, RvcMethod.BUILD_UP) if up > down else (down, RvcMethod.BUILD_DOWN)
