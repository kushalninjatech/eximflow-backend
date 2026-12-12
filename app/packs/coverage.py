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

from app.core.constants import TradeDirection
from app.packs.base import MONEY_KINDS, ChecksumStatus, CountryPack, IncentiveProgram
from app.packs.facts import FactStatus, NoRule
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
    """What a workspace deletion keeps (#73, ADR 0282): each record type for the longest of the
    pack's `retention` rows covering it, else the default. `record_retention` is only the
    summary text now."""
    cap = Capability.RECORD_RETENTION
    rows = [r for r in pack.retention if r.document_types]
    if rows:
        codes = _names(list(dict.fromkeys(r.code for r in rows)))
        return CapabilityDepth(cap, Depth.STANDARD, f"Per record type: {codes}.")
    return CapabilityDepth(
        cap, Depth.BASIC, "The default rule applies: 10 years from the end of the calendar year."
    )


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


# ---------------------------------------------------------------------------------------------
# Pack tiers (ADR 0300): one overall Basic / Standard / Deep per pack, from GLOBAL_PLAN §2, over
# eleven rows that include the pack framework v2 facts (ADR 0230), plus how many of the pack's
# facts are verified. A pack is Deep when every row is Deep, Standard when every row is at least
# Standard, else Basic. Rows read the pack's data only; whether the country has a destination rule
# pack (`app/rules/`) is passed in, so this module stays pure.


_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


class Tier(StrEnum):
    DEEP = "deep"
    STANDARD = "standard"
    BASIC = "basic"


TIER_LABELS: dict[Tier, str] = {
    Tier.DEEP: "Deep",
    Tier.STANDARD: "Standard",
    Tier.BASIC: "Basic",
}


class TierRow(StrEnum):
    TAX_IDS = "tax_ids"
    REGISTRATIONS = "registrations"
    INVOICE_TAX = "invoice_tax"
    DESTINATION = "destination"
    EXPORT_DECLARATION = "export_declaration"
    IMPORT_DECLARATION = "import_declaration"
    PROCEEDS = "proceeds"
    INCENTIVES = "incentives"
    FISCAL_YEAR_NUMBERING = "fiscal_year_numbering"
    RETENTION = "retention"
    RESIDENCY = "residency"


@dataclass(frozen=True, slots=True)
class RowDepth:
    row: TierRow
    depth: Depth  # deep / standard / basic
    basis: str  # why, in words, from the pack's data
    missing: str | None  # what Deep still needs, in words; None when the row is Deep


@dataclass(frozen=True, slots=True)
class PackTier:
    tier: Tier
    rows: tuple[RowDepth, ...]
    facts_verified: int
    facts_to_verify: int


def _same_scope(fact: NoRule, member_state: str | None) -> bool:
    """A union-wide `NoRule` meets every row of data; a member state's, its own and the union's."""
    return fact.member_state is None or member_state in (None, fact.member_state)


def _stated_absent(pack: CountryPack, fact: NoRule) -> tuple[object, ...]:
    """The pack data a `NoRule` says doesn't exist, on the rows where it means "no such rule"
    (nothing on tax ids, where it means "no check digit" beside the tax ids it describes)."""
    match fact.topic:
        case TierRow.REGISTRATIONS:
            return pack.registrations
        case TierRow.INVOICE_TAX:
            return tuple(t for t in pack.tax_treatments if _same_scope(fact, t.member_state))
        case TierRow.PROCEEDS:
            return (pack.realisation,) if pack.realisation is not None else ()
        case TierRow.INCENTIVES:
            return pack.incentive_programs
        case TierRow.FISCAL_YEAR_NUMBERING:
            return tuple(n for n in pack.numbering if _same_scope(fact, n.member_state))
    return ()


# The rows a `NoRule` can bring to Deep; on the others every country has the thing.
NO_RULE_ROWS: frozenset[TierRow] = frozenset(
    {
        TierRow.TAX_IDS,
        TierRow.REGISTRATIONS,
        TierRow.INVOICE_TAX,
        TierRow.PROCEEDS,
        TierRow.INCENTIVES,
        TierRow.FISCAL_YEAR_NUMBERING,
    }
)


def no_rule_contradicts(pack: CountryPack, fact: NoRule) -> bool:
    """True when the pack holds data of the kind the `NoRule` says the country doesn't have
    (a realisation deadline beside "no proceeds rule"): then the `NoRule` doesn't count."""
    return bool(_stated_absent(pack, fact))


def _no_rule(pack: CountryPack, row: TierRow) -> NoRule | None:
    """The pack's statement that the country has no rule for this row (its own member state's or
    union-wide on the EU pack), verified or to verify, unless the pack's data contradicts it."""
    if row not in NO_RULE_ROWS:
        return None
    return next(
        (
            n
            for n in pack.no_rules
            if n.topic == row.value
            and n.member_state in (None, pack.member_state)
            and not no_rule_contradicts(pack, n)
        ),
        None,
    )


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _deep(row: TierRow, basis: str) -> RowDepth:
    return RowDepth(row, Depth.DEEP, basis, None)


def _stated(fact: NoRule) -> str:
    marked = " (to verify)" if fact.status is FactStatus.TO_VERIFY else ""
    return f"Stated: {fact.statement}{marked}"


def _stated_none(row: TierRow, fact: NoRule) -> RowDepth:
    return _deep(row, _stated(fact))


def _tier_tax_ids(pack: CountryPack) -> RowDepth:
    row = TierRow.TAX_IDS
    if not pack.tax_ids:
        missing = "A tax id with a validator and a check digit, or a fact that it has none."
        return RowDepth(row, Depth.BASIC, "No tax ids.", missing)
    by = {s: [t.code for t in pack.tax_ids if t.checksum is s] for s in ChecksumStatus}
    if by[ChecksumStatus.VERIFIED]:
        return _deep(row, f"Published check digit: {_names(by[ChecksumStatus.VERIFIED])}.")
    if by[ChecksumStatus.UNOFFICIAL]:
        return _deep(row, f"Unofficial check digit: {_names(by[ChecksumStatus.UNOFFICIAL])}.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _stated_none(row, stated)
    return RowDepth(
        row,
        Depth.STANDARD,
        f"Format checks only: {_names(by[ChecksumStatus.NONE])}.",
        "A published check digit, or a fact that the tax id has none.",
    )


def _tier_registrations(pack: CountryPack) -> RowDepth:
    row = TierRow.REGISTRATIONS
    validated = [r.code for r in pack.registrations if r.validator is not None]
    if validated:
        return _deep(row, f"Validated registrations: {_names(validated)}.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _stated_none(row, stated)
    if pack.registrations:
        names = _names([r.code for r in pack.registrations])
        return RowDepth(
            row,
            Depth.STANDARD,
            f"Typed registrations: {names}.",
            "A validator for at least one registration.",
        )
    return RowDepth(
        row,
        Depth.BASIC,
        "Tax ids and free-text registrations.",
        "A typed registration with a validator, or a fact that the country has none.",
    )


def _tier_invoice_tax(pack: CountryPack) -> RowDepth:
    row = TierRow.INVOICE_TAX
    proven = [
        t.code
        for t in pack.tax_treatments
        if t.direction is TradeDirection.EXPORT
        and t.evidence is not None
        and t.evidence.codes  # documents needed, or alternatives (#511)
        and t.evidence.deadline is not None
    ]
    if proven:
        return _deep(row, f"Export treatments with evidence and a deadline: {_names(proven)}.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _stated_none(row, stated)
    if pack.tax_treatments:
        names = _names(list(dict.fromkeys(t.code for t in pack.tax_treatments)))
        return RowDepth(
            row,
            Depth.STANDARD,
            f"Tax treatments: {names}.",
            "An export treatment with its evidence: documents and a deadline.",
        )
    return RowDepth(
        row,
        Depth.BASIC,
        "Neutral invoice wording.",
        "An export tax treatment with its evidence (documents and a deadline), or a fact that"
        " the country has no VAT or GST.",
    )


def _tier_destination(pack: CountryPack, has_destination_rule_pack: bool) -> RowDepth:
    row = TierRow.DESTINATION
    filings = [f.code for f in pack.advance_filings if f.direction is TradeDirection.IMPORT]
    parts = []
    if has_destination_rule_pack:
        parts.append("a destination rule pack")
    if filings:
        parts.append(f"import advance filings: {_names(list(dict.fromkeys(filings)))}")
    if parts:
        return _deep(row, _sentence(" and ".join(parts) + "."))
    return RowDepth(
        row,
        Depth.BASIC,
        "The global rules only.",
        "A destination rule pack for goods entering the country, or an import advance filing.",
    )


def _tier_declaration(pack: CountryPack, direction: TradeDirection) -> RowDepth:
    export = direction is TradeDirection.EXPORT
    row = TierRow.EXPORT_DECLARATION if export else TierRow.IMPORT_DECLARATION
    own = pack.declarations_for(direction)
    with_schema = [d.code for d in own if d.schema is not None]
    named = [d.code for d in own if d.system]
    value = pack.customs_value
    levies = [rule for rule in value if rule.levies]
    if export:
        if with_schema:
            return _deep(row, f"Fields, rules and events: {_names(with_schema)}.")
        missing = "An export declaration schema (fields, rules, events)."
        if named:
            return RowDepth(
                row, Depth.STANDARD, f"National declarations: {_names(named)}.", missing
            )
        return RowDepth(row, Depth.BASIC, "Generic export declaration.", missing)
    if with_schema and levies:
        basis = f"Fields, rules and events: {_names(with_schema)}; customs value with levies."
        return _deep(row, basis)
    needs = []
    if not with_schema:
        needs.append("an import declaration schema (fields, rules, events)")
    if not levies:
        needs.append("a customs value rule with its levies")
    missing = _sentence(" and ".join(needs) + ".")
    if named and value:
        basis = f"National declarations: {_names(named)}; customs value {value[0].basis.value}."
        return RowDepth(row, Depth.STANDARD, basis, missing)
    have = []
    if named:
        have.append(f"national declarations: {_names(named)}")
    if value:
        have.append(f"customs value {value[0].basis.value}")
    basis = _sentence("; ".join(have) + ".") if have else "Generic import declaration."
    return RowDepth(row, Depth.BASIC, basis, missing)


def _tier_proceeds(pack: CountryPack) -> RowDepth:
    row = TierRow.PROCEEDS
    scheme = pack.realisation
    if scheme is not None and scheme.periods:
        return _deep(row, f"{scheme.name}: {len(scheme.periods)} dated periods.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _stated_none(row, stated)
    if scheme is not None and scheme.deadline_months:
        basis = f"{scheme.name}: within {scheme.deadline_months} months."
        return RowDepth(row, Depth.STANDARD, basis, "Dated realisation periods.")
    if scheme is not None:
        basis = f"{scheme.name}, stages only."
        return RowDepth(row, Depth.BASIC, basis, "Dated realisation periods.")
    missing = "Dated realisation periods, or a fact that the country has no proceeds rule."
    return RowDepth(row, Depth.BASIC, "No export-proceeds rule stated.", missing)


def _tier_incentives(pack: CountryPack) -> RowDepth:
    row = TierRow.INCENTIVES
    tracked = [p.code for p in pack.incentive_programs if _tracked(p)]
    if tracked:
        return _deep(row, f"Claim windows and blocker rules: {_names(tracked)}.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _stated_none(row, stated)
    tracked_needs = "A programme with blocker rules, claim windows and sources"
    if pack.incentive_programs:
        names = _names([p.code for p in pack.incentive_programs])
        return RowDepth(row, Depth.STANDARD, f"Programmes by name: {names}.", tracked_needs + ".")
    missing = tracked_needs + ", or a fact that the country has no export incentive."
    return RowDepth(row, Depth.BASIC, "No refund, incentive or relief programmes.", missing)


def _tier_fiscal_year_numbering(pack: CountryPack) -> RowDepth:
    row = TierRow.FISCAL_YEAR_NUMBERING
    month = _MONTHS[pack.fiscal_year_start_month - 1]
    documents = list(dict.fromkeys(n.document for n in pack.numbering))
    if documents:
        return _deep(row, f"Fiscal year from {month}; numbering rules: {_names(documents)}.")
    stated = _no_rule(pack, row)
    if stated is not None:
        return _deep(row, f"Fiscal year from {month}. {_stated(stated)}")
    return RowDepth(
        row,
        Depth.STANDARD,
        f"Fiscal year from {month}; no numbering rule.",
        "An invoice numbering rule, or a fact that the country has none.",
    )


def _tier_retention(pack: CountryPack) -> RowDepth:
    row = TierRow.RETENTION
    if pack.retention:
        codes = _names(list(dict.fromkeys(r.code for r in pack.retention)))
        return _deep(row, f"Per record type: {codes}.")
    missing = "Retention per record type with its legal basis."
    rule = pack.record_retention
    if rule is not None:
        return RowDepth(row, Depth.STANDARD, f"{rule.years} years: {rule.basis}", missing)
    return RowDepth(row, Depth.BASIC, "The default rule applies.", missing)


def _tier_residency(pack: CountryPack) -> RowDepth:
    row = TierRow.RESIDENCY
    if pack.residency is not None:
        cells = ", ".join(pack.residency.suggested_cells)
        return _deep(row, f"Suggested cells: {cells}.")
    return RowDepth(row, Depth.BASIC, "Home cell by region.", "A residency note: suggested cells.")


def _to_verify_count(pack: CountryPack) -> tuple[int, int]:
    """(verified, to verify) over the keyed facts plus programmes, claim windows, realisation
    periods and parameters, by the rule `make verify-report` uses (ADR 0127): programmes and
    windows marked `verified=False`, periods and parameters with a `verify` note."""
    verified = to_verify = 0
    for _, fact in pack.keyed_facts():
        if fact.status is FactStatus.TO_VERIFY:
            to_verify += 1
        else:
            verified += 1
    flags: list[bool] = []
    for p in pack.incentive_programs:
        flags.append(not p.verified)
        for w in (*p.windows, *(w for t in p.claim_types for w in t.windows)):
            flags.append(not w.verified)
    if pack.realisation is not None:
        flags.extend(bool(period.verify) for period in pack.realisation.periods)
    flags.extend(bool(param.verify) for param in pack.parameters)
    to_verify += sum(flags)
    verified += len(flags) - sum(flags)
    return verified, to_verify


def pack_tier(pack: CountryPack, *, has_destination_rule_pack: bool) -> PackTier:
    """The pack's tier, its eleven rows in `TierRow` order and its verification counts."""
    rows = (
        _tier_tax_ids(pack),
        _tier_registrations(pack),
        _tier_invoice_tax(pack),
        _tier_destination(pack, has_destination_rule_pack),
        _tier_declaration(pack, TradeDirection.EXPORT),
        _tier_declaration(pack, TradeDirection.IMPORT),
        _tier_proceeds(pack),
        _tier_incentives(pack),
        _tier_fiscal_year_numbering(pack),
        _tier_retention(pack),
        _tier_residency(pack),
    )
    if all(r.depth is Depth.DEEP for r in rows):
        tier = Tier.DEEP
    elif all(r.depth in (Depth.DEEP, Depth.STANDARD) for r in rows):
        tier = Tier.STANDARD
    else:
        tier = Tier.BASIC
    verified, to_verify = _to_verify_count(pack)
    return PackTier(tier, rows, verified, to_verify)
