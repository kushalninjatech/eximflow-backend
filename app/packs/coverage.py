"""How deep each country pack goes, per capability (ADR 0127), computed from the pack's own data
so the answer can't drift from what the code does. `GET /country-packs` shows it and the public
pack-coverage page reads it.

Depths, from most to least:

- **deep**: the pack checks and computes (published check digits, tariff-line rates, declaration
  schemas, claim windows with blocker rules, dated realisation periods).
- **standard**: the pack knows the national specifics (national tariff digits, named declarations
  and systems, documented programmes with sources, a realisation deadline, its own registrations or
  retention rule).
- **basic**: the generic behaviour, named where the country differs (HS-6, generic declarations,
  programmes listed by name, free-text registrations, the default retention rule).
- **none**: the pack has nothing for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.packs.base import MONEY_KINDS, ChecksumStatus, CountryPack, IncentiveProgram
from app.packs.tariff import TariffData


class Depth(StrEnum):
    DEEP = "deep"
    STANDARD = "standard"
    BASIC = "basic"
    NONE = "none"


class Capability(StrEnum):
    TAX_IDS = "tax_ids"
    TARIFF = "tariff"
    CUSTOMS = "customs"
    INCENTIVES = "incentives"  # the refund and incentive tracker
    REALISATION = "realisation"
    REGISTRATIONS = "registrations"
    RECORD_RETENTION = "record_retention"


@dataclass(frozen=True, slots=True)
class CapabilityDepth:
    capability: Capability
    depth: Depth
    basis: str  # why, in words, from the pack's data


def _names(codes: list[str]) -> str:
    return ", ".join(codes[:6]) + (f" and {len(codes) - 6} more" if len(codes) > 6 else "")


def _tax_ids(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.TAX_IDS
    if not pack.tax_ids:
        return CapabilityDepth(cap, Depth.NONE, "No tax ids.")
    by = {s: [t.code for t in pack.tax_ids if t.checksum is s] for s in ChecksumStatus}
    if by[ChecksumStatus.VERIFIED]:
        names = _names(by[ChecksumStatus.VERIFIED])
        return CapabilityDepth(cap, Depth.DEEP, f"Published check digit: {names}.")
    if by[ChecksumStatus.UNOFFICIAL]:
        names = _names(by[ChecksumStatus.UNOFFICIAL])
        return CapabilityDepth(cap, Depth.STANDARD, f"Unofficial check digit: {names}.")
    names = _names(by[ChecksumStatus.NONE])
    return CapabilityDepth(cap, Depth.BASIC, f"Format checks only: {names}.")


def _tariff(pack: CountryPack, data: TariffData | None) -> CapabilityDepth:
    cap = Capability.TARIFF
    if data is not None and (data.rates or data.policy_rules or data.policy_default):
        parts = []
        if data.rates:
            programmes = sorted({r.programme for r in data.rates})
            parts.append(f"{len(data.rates)} dated rate rows ({', '.join(programmes)})")
        if data.policy_default or data.policy_rules:
            parts.append("export policy")
        return CapabilityDepth(cap, Depth.DEEP, f"{pack.tariff.name}: " + "; ".join(parts) + ".")
    digits = sorted({*pack.tariff.import_digits, *pack.tariff.export_digits})
    if max(digits) > 6:
        shown = "/".join(str(d) for d in digits)
        return CapabilityDepth(cap, Depth.STANDARD, f"{pack.tariff.name}, {shown} digits.")
    return CapabilityDepth(cap, Depth.BASIC, "HS 6 digits.")


def _customs(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.CUSTOMS
    if not pack.declarations:
        return CapabilityDepth(cap, Depth.NONE, "No customs declarations.")
    with_schema = [d.code for d in pack.declarations if d.schema is not None]
    if with_schema:
        return CapabilityDepth(cap, Depth.DEEP, f"Fields, rules and events: {_names(with_schema)}.")
    named = [d.code for d in pack.declarations if d.system]
    if named:
        return CapabilityDepth(cap, Depth.STANDARD, f"National declarations: {_names(named)}.")
    return CapabilityDepth(cap, Depth.BASIC, "Generic export and import declarations.")


def _tracked(p: IncentiveProgram) -> bool:
    windows = p.windows or any(t.windows for t in p.claim_types)
    return p.kind in MONEY_KINDS and bool(p.rules) and bool(windows) and bool(p.sources)


def _documented(p: IncentiveProgram) -> bool:
    return bool(p.sources) and bool(p.steps or p.records)


def _incentives(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.INCENTIVES
    programmes = pack.incentive_programs
    if not programmes:
        return CapabilityDepth(cap, Depth.NONE, "No refund, incentive or relief programmes.")
    tracked = [p.code for p in programmes if _tracked(p)]
    if tracked:
        basis = f"Claim windows and blocker rules: {_names(tracked)}."
        return CapabilityDepth(cap, Depth.DEEP, basis)
    documented = [p.code for p in programmes if _documented(p)]
    if documented:
        return CapabilityDepth(
            cap, Depth.STANDARD, f"Documented with sources: {_names(documented)}."
        )
    names = _names([p.code for p in programmes])
    return CapabilityDepth(cap, Depth.BASIC, f"Programmes listed by name: {names}.")


def _realisation(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.REALISATION
    scheme = pack.realisation
    if scheme is None:
        return CapabilityDepth(cap, Depth.NONE, "No export-proceeds realisation rule.")
    if scheme.periods and (scheme.certificate is not None or pack.remittance is not None):
        return CapabilityDepth(
            cap,
            Depth.DEEP,
            f"{scheme.name}: {len(scheme.periods)} dated periods, certificate import.",
        )
    if scheme.deadline_months or scheme.periods:
        return CapabilityDepth(cap, Depth.STANDARD, f"{scheme.name}, with a deadline.")
    return CapabilityDepth(cap, Depth.BASIC, f"{scheme.name}, stages only.")


def _registrations(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.REGISTRATIONS
    if pack.registrations:
        names = _names([r.code for r in pack.registrations])
        return CapabilityDepth(cap, Depth.STANDARD, f"National registrations: {names}.")
    return CapabilityDepth(cap, Depth.BASIC, "Tax ids and free-text registrations.")


def _retention(pack: CountryPack) -> CapabilityDepth:
    cap = Capability.RECORD_RETENTION
    rule = pack.record_retention
    if rule is not None and pack.code != "_global":
        return CapabilityDepth(cap, Depth.STANDARD, f"{rule.years} years: {rule.basis}")
    if rule is not None:
        return CapabilityDepth(cap, Depth.BASIC, f"Default: {rule.years} years.")
    return CapabilityDepth(cap, Depth.BASIC, "The default rule applies.")


def coverage(pack: CountryPack, tariff: TariffData | None) -> tuple[CapabilityDepth, ...]:
    """Every capability's depth for this pack, in `Capability` order."""
    return (
        _tax_ids(pack),
        _tariff(pack, tariff),
        _customs(pack),
        _incentives(pack),
        _realisation(pack),
        _registrations(pack),
        _retention(pack),
    )
