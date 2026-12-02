"""Tariff-line data a country pack owns (ADR 0084): the export policy of a national tariff code and
the incentive rates notified against it, both effective-dated.

Pure data plus resolution rules, no I/O. A pack registers its `TariffData` in
`app.packs.tariff_registry.TARIFF_DATA`; a country without one answers "no pack data" (the
product screen then shows the code only). The rules:

- **Export policy**: the longest code prefix with a rule in force on the date wins (ties: the
  latest `valid_from`); without one, the pack's default policy applies with `basis = default`,
  and `rules_complete` says whether the pack holds the jurisdiction's full list of regulated
  entries (if not, the screen asks the person to confirm against the official schedule).
- **Incentive rates**: per programme, the longest prefix in force on the date (ties: the latest
  `valid_from`) among the rates that cover the destination (a rate may be limited to some
  destination countries or exclude some; without a destination only unrestricted rates apply).
  Scheme-wide adjustments in force on the date (e.g. "50% of the notified rates outside chapters
  1-24") multiply the notified rate and cap; the result keeps both figures and every source.

Rates are percentages of the FOB value with an optional cap per unit of quantity, as the schemes
publish them. Nothing here computes a claim amount: costing reads the rate, claims stay with the
incentive module (ADR 0045). A rate not confirmed against a primary source carries
`verified=False`; `costing_rates` leaves it out, so automatic costing never prices it in (ADR 0126).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

_HUNDREDTHS = Decimal("0.0001")


class ExportPolicy(StrEnum):
    FREE = "free"
    RESTRICTED = "restricted"
    PROHIBITED = "prohibited"
    # Exports only through a State Trading Enterprise.
    STE = "ste"


class PolicyBasis(StrEnum):
    LISTED = "listed"  # an entry for this code (or a prefix of it) in the pack
    DEFAULT = "default"  # the jurisdiction's general rule for goods not listed
    NONE = "none"  # the pack has no export-policy data


def _in_force(valid_from: date | None, valid_to: date | None, on: date) -> bool:
    return (valid_from is None or valid_from <= on) and (valid_to is None or on <= valid_to)


@dataclass(frozen=True, slots=True)
class PolicyRule:
    prefix: str  # 2-12 digits of the national code
    policy: ExportPolicy
    conditions: str = ""
    valid_from: date | None = None
    valid_to: date | None = None
    source: str = ""

    def __post_init__(self) -> None:
        _check_prefix(self.prefix)


@dataclass(frozen=True, slots=True)
class IncentiveRate:
    programme: str  # the pack's incentive programme code (RODTEP, DRAWBACK...)
    prefix: str  # the tariff item the rate is notified against (or a shorter prefix)
    rate_pct: Decimal  # % of the FOB value
    valid_from: date
    valid_to: date | None = None
    cap_amount: Decimal | None = None  # per `cap_unit` of quantity, in `cap_currency`
    cap_currency: str | None = None
    cap_unit: str | None = None  # UN/ECE Rec 20
    source: str = ""
    # False when the figure comes from a secondary source and is awaiting confirmation.
    verified: bool = True
    # ISO countries the rate is limited to (empty: every destination) or that it excludes.
    destinations: frozenset[str] = frozenset()
    excluded_destinations: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _check_prefix(self.prefix)
        for country in (*self.destinations, *self.excluded_destinations):
            if not (
                len(country) == 2 and country.isascii() and country.isalpha() and country.isupper()
            ):
                raise ValueError(f"destination must be an ISO country code: {country!r}")
        if self.destinations & self.excluded_destinations:
            raise ValueError("a destination can't be both listed and excluded")
        if not Decimal(0) <= self.rate_pct <= Decimal(100):
            raise ValueError("rate_pct must be 0-100")
        cap = (self.cap_amount, self.cap_currency, self.cap_unit)
        if any(v is not None for v in cap) and any(v is None for v in cap):
            raise ValueError("a cap needs its amount, currency and unit")
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to is before valid_from")

    def covers(self, destination: str | None) -> bool:
        """Whether the rate applies to exports to `destination` (None: not known yet)."""
        if destination is None:
            return not self.destinations
        if destination in self.excluded_destinations:
            return False
        return not self.destinations or destination in self.destinations


@dataclass(frozen=True, slots=True)
class RateAdjustment:
    """A scheme-wide change to notified rates and caps (both multiplied by `factor`)."""

    programme: str
    factor: Decimal
    valid_from: date
    valid_to: date | None = None
    # Chapters the adjustment does not apply to.
    excluded_chapters: frozenset[int] = frozenset()
    note: str = ""
    source: str = ""
    verified: bool = True

    def applies(self, code: str, on: date) -> bool:
        return _in_force(self.valid_from, self.valid_to, on) and (
            int(code[:2]) not in self.excluded_chapters
        )


@dataclass(frozen=True, slots=True)
class PolicyResult:
    policy: ExportPolicy | None
    basis: PolicyBasis
    conditions: str
    matched_prefix: str | None
    valid_from: date | None
    valid_to: date | None
    # Whether the pack holds every regulated entry of the jurisdiction (see module docstring).
    rules_complete: bool
    source: str


@dataclass(frozen=True, slots=True)
class RateResult:
    programme: str
    matched_prefix: str
    rate_pct: Decimal  # after adjustments
    notified_rate_pct: Decimal
    cap_amount: Decimal | None  # after adjustments
    notified_cap_amount: Decimal | None
    cap_currency: str | None
    cap_unit: str | None
    valid_from: date
    valid_to: date | None
    verified: bool
    sources: tuple[str, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TariffData:
    country: str
    policy_default: ExportPolicy | None = None
    policy_default_basis: str = ""
    policy_rules: tuple[PolicyRule, ...] = ()
    rules_complete: bool = False
    rates: tuple[IncentiveRate, ...] = ()
    adjustments: tuple[RateAdjustment, ...] = ()
    notes: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()

    def export_policy(self, code: str, on: date) -> PolicyResult:
        rule = _best(
            [r for r in self.policy_rules if _matches(r.prefix, code)],
            on,
            key=lambda r: (len(r.prefix), r.valid_from or date.min),
        )
        if rule is not None:
            return PolicyResult(
                rule.policy,
                PolicyBasis.LISTED,
                rule.conditions,
                rule.prefix,
                rule.valid_from,
                rule.valid_to,
                self.rules_complete,
                rule.source,
            )
        if self.policy_default is None:
            return PolicyResult(
                None, PolicyBasis.NONE, "", None, None, None, self.rules_complete, ""
            )
        return PolicyResult(
            self.policy_default,
            PolicyBasis.DEFAULT,
            "",
            None,
            None,
            None,
            self.rules_complete,
            self.policy_default_basis,
        )

    def incentive_rates(
        self, code: str, on: date, *, destination: str | None = None
    ) -> tuple[RateResult, ...]:
        """One rate per programme with a rate in force for `code` on `on` (for exports to
        `destination` when given), by programme code."""
        out: list[RateResult] = []
        for programme in sorted({r.programme for r in self.rates}):
            found = self.incentive_rate(programme, code, on, destination=destination)
            if found is not None:
                out.append(found)
        return tuple(out)

    def costing_rates(self, code: str, on: date) -> tuple[RateResult, ...]:
        """The rates automatic costing may use (ADR 0126): verified only. A rate (or an adjustment
        to it) awaiting confirmation is shown to people, never priced in automatically."""
        return tuple(r for r in self.incentive_rates(code, on) if r.verified)

    def incentive_rate(
        self, programme: str, code: str, on: date, *, destination: str | None = None
    ) -> RateResult | None:
        """The rate of one programme for `code` on `on`, or None when the pack has none."""
        rate = _best(
            [
                r
                for r in self.rates
                if r.programme == programme and _matches(r.prefix, code) and r.covers(destination)
            ],
            on,
            key=lambda r: (len(r.prefix), r.valid_from),
        )
        return None if rate is None else self._adjusted(rate, code, on)

    def _adjusted(self, rate: IncentiveRate, code: str, on: date) -> RateResult:
        factor = Decimal(1)
        sources = [rate.source] if rate.source else []
        notes: list[str] = []
        verified = rate.verified
        valid_from, valid_to = rate.valid_from, rate.valid_to
        for adj in self.adjustments:
            if adj.programme != rate.programme or not adj.applies(code, on):
                continue
            factor *= adj.factor
            verified = verified and adj.verified
            valid_from = max(valid_from, adj.valid_from)
            valid_to = _earliest(valid_to, adj.valid_to)
            if adj.source:
                sources.append(adj.source)
            if adj.note:
                notes.append(adj.note)
        cap = None if rate.cap_amount is None else (rate.cap_amount * factor).quantize(_HUNDREDTHS)
        return RateResult(
            programme=rate.programme,
            matched_prefix=rate.prefix,
            rate_pct=(rate.rate_pct * factor).quantize(_HUNDREDTHS),
            notified_rate_pct=rate.rate_pct,
            cap_amount=cap,
            notified_cap_amount=rate.cap_amount,
            cap_currency=rate.cap_currency,
            cap_unit=rate.cap_unit,
            valid_from=valid_from,
            valid_to=valid_to,
            verified=verified,
            sources=tuple(sources),
            notes=tuple(notes),
        )


def _check_prefix(prefix: str) -> None:
    if not (prefix.isascii() and prefix.isdigit() and 2 <= len(prefix) <= 12):
        raise ValueError(f"tariff prefix must be 2-12 digits: {prefix!r}")


def _matches(prefix: str, code: str) -> bool:
    return code.startswith(prefix)


def _earliest(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


class _Dated(Protocol):
    @property
    def valid_from(self) -> date | None: ...
    @property
    def valid_to(self) -> date | None: ...


def _best[R: _Dated](
    rules: Sequence[R], on: date, *, key: Callable[[R], tuple[int, date]]
) -> R | None:
    """The rule in force on `on` with the highest key (longest prefix, then latest start)."""
    live = [r for r in rules if _in_force(r.valid_from, r.valid_to, on)]
    return max(live, key=key) if live else None
