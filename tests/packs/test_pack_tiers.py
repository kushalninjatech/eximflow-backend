"""Pack tiers (ADR 0300): Basic / Standard / Deep per pack from GLOBAL_PLAN §2, computed from the
pack's own data, with the verification counts the API shows; `NoRule` facts for "the country has
no such rule"; and the `assert_deep` helper country tickets call."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    ClaimWindow,
    CountryPack,
    DeadlineAnchor,
    DeclarationType,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
    RealisationPeriod,
    RealisationScheme,
    RealisationStage,
    RecordRetention,
    RegistrationType,
    StageRecorder,
    TariffSchedule,
    TaxIdType,
)
from app.packs.coverage import NO_RULE_ROWS as ROWS_A_NO_RULE_MEETS
from app.packs.coverage import (
    Depth,
    PackTier,
    RowDepth,
    Tier,
    TierRow,
    no_rule_contradicts,
    pack_tier,
)
from app.packs.customs import DeclarationSchema
from app.packs.facts import (
    CUSTOMS_VALUE,
    NO_RULE_TOPICS,
    AdvanceFiling,
    CustomsValueRule,
    Deadline,
    DeadlineEvent,
    Destination,
    EvidenceRule,
    FactStatus,
    FilingDeadline,
    ImportLevy,
    NoRule,
    NumberingRule,
    Provenance,
    Residency,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TransportMode,
    ValueBasis,
    to_verify,
    verified,
)
from app.packs.registry import get_pack, list_packs
from app.services.country_pack_service import has_destination_rule_pack, tier_of
from app.validators.result import Result, passed
from tests.packs.deep import assert_deep
from tests.packs.pack_baseline import RANK, ROW_FLOOR, TODAY
from tests.packs.pack_contents import no_rule_problems, problems

PACKS = list_packs()
IDS = [p.code for p in PACKS]
SOURCE = verified("https://example.gov/rule")
LATER = to_verify("Research note", what="Read the regulation.")
URL = ("https://example.gov/programme",)


def _accept(raw: str) -> Result[str]:
    return passed(raw.strip())


def _blocker_free(_facts: object) -> None:
    return None


def no_rule(topic: str, provenance: Provenance = SOURCE, code: str | None = None) -> NoRule:
    return NoRule(
        code=code or f"NO_{topic.upper()}",
        topic=topic,
        statement=f"The country has no {topic.replace('_', ' ')} rule.",
        provenance=provenance,
    )


def synthetic_deep() -> CountryPack:
    """A made-up country ("Testland", code ZZ) whose data satisfies every row at Deep."""
    evidence = EvidenceRule(
        documents=("CUSTOMS_DEC",),
        deadline=Deadline(start=StartEvent.EXPORT, rule="Within three months", months=3),
        provenance=SOURCE,
    )
    return CountryPack(
        code="ZZ",
        name="Testland",
        default_currency="EUR",
        fiscal_year_start_month=4,
        tariff=TariffSchedule("Testland tariff", import_digits=(8,)),
        tax_ids=(TaxIdType("TIN", "Tax id", _accept, checksum=ChecksumStatus.VERIFIED),),
        registrations=(RegistrationType("EXPORTER", "Exporter number", _accept),),
        tax_treatments=(
            TaxTreatment(
                code="EXPORT_ZERO",
                name="Export",
                applies_when="Goods leave the country",
                legal_basis="Tax Act s.1",
                destinations=(Destination.ABROAD,),
                effect=TaxEffect.ZERO_RATED,
                evidence=evidence,
                provenance=SOURCE,
            ),
        ),
        declarations=(
            DeclarationType(
                "EXPORT_DEC",
                "Export declaration",
                TradeDirection.EXPORT,
                "TSYS",
                DeclarationSchema(),
            ),
            DeclarationType(
                "IMPORT_DEC",
                "Import declaration",
                TradeDirection.IMPORT,
                "TSYS",
                DeclarationSchema(),
            ),
        ),
        customs_value=(
            CustomsValueRule(
                basis=ValueBasis.CIF,
                description="Transaction value plus freight and insurance",
                legal_basis="Customs Act s.2",
                levies=(
                    ImportLevy(code="DUTY", name="Duty", base=(CUSTOMS_VALUE,), provenance=SOURCE),
                ),
                provenance=SOURCE,
            ),
        ),
        realisation=RealisationScheme(
            name="Proceeds rule",
            stages=(RealisationStage("paid", "Paid", StageRecorder.PAYMENT),),
            periods=(RealisationPeriod(9, "invoice date", URL),),
        ),
        incentive_programs=(
            IncentiveProgram(
                "REFUND",
                "Export refund",
                rules=(_blocker_free,),
                kind=ProgrammeKind.REFUND,
                sources=URL,
                windows=(ClaimWindow(DeadlineAnchor.EXPORT_DATE, "One year", URL, months=12),),
            ),
        ),
        numbering=(
            NumberingRule(document="CI", rule="Sequential", max_length=16, provenance=SOURCE),
        ),
        retention=(
            RetentionRule(
                code="BOOKS",
                name="Books",
                years=6,
                start=StartEvent.END_OF_FISCAL_YEAR,
                legal_basis="Accounts Act s.3",
                provenance=SOURCE,
            ),
        ),
        record_retention=RecordRetention(6, frozenset({"CI"}), "Six years"),
        residency=Residency(suggested_cells=("eu-1",)),
    )


def tier(pack: CountryPack, destination: bool = True) -> PackTier:
    return pack_tier(pack, has_destination_rule_pack=destination)


def row(found: PackTier, which: TierRow) -> RowDepth:
    return next(r for r in found.rows if r.row is which)


# What removing one Deep requirement looks like, per row: (pack change, destination rule pack).
type Strip = Callable[[CountryPack], CountryPack]


def _replace(**changes: object) -> Strip:
    return lambda p: dataclasses.replace(p, **changes)  # type: ignore[arg-type]


def _no_checksum(p: CountryPack) -> CountryPack:
    return dataclasses.replace(
        p, tax_ids=tuple(dataclasses.replace(t, checksum=ChecksumStatus.NONE) for t in p.tax_ids)
    )


def _no_validator(p: CountryPack) -> CountryPack:
    regs = tuple(dataclasses.replace(r, validator=None) for r in p.registrations)
    return dataclasses.replace(p, registrations=regs)


def _no_evidence(p: CountryPack) -> CountryPack:
    treatments = tuple(dataclasses.replace(t, evidence=None) for t in p.tax_treatments)
    return dataclasses.replace(p, tax_treatments=treatments)


def _no_schema(direction: TradeDirection) -> Strip:
    def strip(p: CountryPack) -> CountryPack:
        decls = tuple(
            dataclasses.replace(d, schema=None) if d.direction is direction else d
            for d in p.declarations
        )
        return dataclasses.replace(p, declarations=decls)

    return strip


def _no_levies(p: CountryPack) -> CountryPack:
    value = tuple(dataclasses.replace(v, levies=()) for v in p.customs_value)
    return dataclasses.replace(p, customs_value=value)


def _deadline_only(p: CountryPack) -> CountryPack:
    assert p.realisation is not None
    scheme = dataclasses.replace(p.realisation, periods=(), deadline_months=9)
    return dataclasses.replace(p, realisation=scheme)


def _no_rules(p: CountryPack) -> CountryPack:
    programmes = tuple(dataclasses.replace(x, rules=()) for x in p.incentive_programs)
    return dataclasses.replace(p, incentive_programs=programmes)


STRIPS: dict[TierRow, tuple[Strip, bool, Tier]] = {
    TierRow.TAX_IDS: (_no_checksum, True, Tier.STANDARD),
    TierRow.REGISTRATIONS: (_no_validator, True, Tier.STANDARD),
    TierRow.INVOICE_TAX: (_no_evidence, True, Tier.STANDARD),
    TierRow.DESTINATION: (_replace(), False, Tier.BASIC),
    TierRow.EXPORT_DECLARATION: (_no_schema(TradeDirection.EXPORT), True, Tier.STANDARD),
    TierRow.IMPORT_DECLARATION: (_no_levies, True, Tier.STANDARD),
    TierRow.PROCEEDS: (_deadline_only, True, Tier.STANDARD),
    TierRow.INCENTIVES: (_no_rules, True, Tier.STANDARD),
    TierRow.FISCAL_YEAR_NUMBERING: (_replace(numbering=()), True, Tier.STANDARD),
    TierRow.RETENTION: (_replace(retention=()), True, Tier.STANDARD),
    TierRow.RESIDENCY: (_replace(residency=None), True, Tier.BASIC),
}


# ---------------------------------------------------------------------------------------------
# AC1


@pytest.mark.parametrize("destination", [True, False])
def test_ac1_rows_in_order_with_basis(destination: bool) -> None:
    found = pack_tier(get_pack("IN"), has_destination_rule_pack=destination)
    assert isinstance(found.tier, Tier)
    assert [r.row for r in found.rows] == list(TierRow)
    assert len(found.rows) == 11
    for r in found.rows:
        assert r.basis.strip(), r
        assert r.basis[0].isupper(), r
        assert r.basis.endswith((".", ")")), r
        assert (r.missing is None) == (r.depth is Depth.DEEP), r
        assert r.depth in (Depth.DEEP, Depth.STANDARD, Depth.BASIC)
        if r.missing is not None:
            assert r.missing.strip(), r
            assert r.missing.endswith("."), r


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_every_pack_has_a_tier_and_eleven_explained_rows(pack: CountryPack) -> None:
    found = tier_of(pack)
    assert [r.row for r in found.rows] == list(TierRow)
    assert all(r.basis.strip() for r in found.rows)
    assert all((r.missing is None) == (r.depth is Depth.DEEP) for r in found.rows)
    depths = {r.depth for r in found.rows}
    expected = (
        Tier.DEEP
        if depths == {Depth.DEEP}
        else Tier.STANDARD
        if Depth.BASIC not in depths
        else Tier.BASIC
    )
    assert found.tier is expected


def test_india_is_deep_today() -> None:
    assert tier_of(get_pack("IN")).tier is Tier.DEEP


def test_tier_reads_only_pack_data_not_the_country_code() -> None:
    renamed = dataclasses.replace(synthetic_deep(), code="YY", name="Elsewhere")
    assert tier(renamed) == tier(synthetic_deep())


# ---------------------------------------------------------------------------------------------
# AC2


def test_ac2_synthetic_deep_pack_and_each_missing_row() -> None:
    pack = synthetic_deep()
    assert problems(pack) == []
    found = tier(pack)
    assert found.tier is Tier.DEEP, [r for r in found.rows if r.missing]
    assert all(r.depth is Depth.DEEP and r.missing is None for r in found.rows)
    assert set(STRIPS) == set(TierRow)
    for which, (strip, destination, expected) in STRIPS.items():
        weaker = tier(strip(pack), destination)
        assert weaker.tier is expected, which
        below = [r.row for r in weaker.rows if r.missing is not None]
        assert below == [which], (which, below)
        gap = next(r for r in weaker.rows if r.row is which)
        assert gap.depth is (Depth.BASIC if expected is Tier.BASIC else Depth.STANDARD)


@pytest.mark.parametrize("which", list(TierRow), ids=[r.value for r in TierRow])
def test_ac2_each_row_names_what_deep_needs(which: TierRow) -> None:
    strip, destination, _ = STRIPS[which]
    gap = next(r for r in tier(strip(synthetic_deep()), destination).rows if r.row is which)
    assert gap.missing
    assert gap.missing.endswith(".")


def test_destination_is_deep_by_an_import_advance_filing_alone() -> None:
    filing = AdvanceFiling(
        code="ENTRY_SUMMARY",
        name="Entry summary",
        direction=TradeDirection.IMPORT,
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.LOADING,
                rule="24 hours before loading",
                hours_before=24,
            ),
        ),
        provenance=SOURCE,
    )
    pack = dataclasses.replace(synthetic_deep(), advance_filings=(filing,))
    found = tier(pack, destination=False)
    assert found.tier is Tier.DEEP
    assert row(found, TierRow.DESTINATION).basis == "Import advance filings: ENTRY_SUMMARY."
    export_only = dataclasses.replace(filing, direction=TradeDirection.EXPORT)
    other = tier(dataclasses.replace(pack, advance_filings=(export_only,)), destination=False)
    assert other.tier is Tier.BASIC


def test_lower_rows_reach_basic() -> None:
    bare = dataclasses.replace(
        synthetic_deep(),
        tax_ids=(),
        registrations=(),
        tax_treatments=(),
        declarations=(),
        customs_value=(),
        realisation=None,
        incentive_programs=(),
        retention=(),
        record_retention=None,
    )
    found = tier(bare, destination=False)
    assert found.tier is Tier.BASIC
    basic = {r.row for r in found.rows if r.depth is Depth.BASIC}
    assert basic == set(TierRow) - {TierRow.FISCAL_YEAR_NUMBERING, TierRow.RESIDENCY}


def test_unofficial_check_digit_is_deep_for_tiers() -> None:
    pack = synthetic_deep()
    tax_ids = tuple(
        dataclasses.replace(t, checksum=ChecksumStatus.UNOFFICIAL) for t in pack.tax_ids
    )
    found = tier(dataclasses.replace(pack, tax_ids=tax_ids))
    assert row(found, TierRow.TAX_IDS).basis == "Unofficial check digit: TIN."
    assert found.tier is Tier.DEEP


def test_import_declaration_needs_both_schema_and_levies() -> None:
    no_schema = tier(_no_schema(TradeDirection.IMPORT)(synthetic_deep()))
    gap = next(r for r in no_schema.rows if r.row is TierRow.IMPORT_DECLARATION)
    assert gap.depth is Depth.STANDARD
    assert gap.missing == "An import declaration schema (fields, rules, events)."
    neither = tier(_no_levies(_no_schema(TradeDirection.IMPORT)(synthetic_deep())))
    gap = next(r for r in neither.rows if r.row is TierRow.IMPORT_DECLARATION)
    assert gap.missing == (
        "An import declaration schema (fields, rules, events) and a customs value rule with its"
        " levies."
    )
    no_value = tier(dataclasses.replace(synthetic_deep(), customs_value=()))
    gap = next(r for r in no_value.rows if r.row is TierRow.IMPORT_DECLARATION)
    assert gap.depth is Depth.BASIC


# ---------------------------------------------------------------------------------------------
# AC3 (and the amendment: numbering, invoice tax and registrations; tax ids per the table)

# Each row "no such rule" can satisfy, and how to take away the data that would make it Deep.
NO_RULE_ROWS: dict[TierRow, Strip] = {
    TierRow.PROCEEDS: _replace(realisation=None),
    TierRow.INCENTIVES: _replace(incentive_programs=()),
    TierRow.FISCAL_YEAR_NUMBERING: _replace(numbering=()),
    TierRow.INVOICE_TAX: _replace(tax_treatments=()),
    TierRow.REGISTRATIONS: _replace(registrations=()),
    TierRow.TAX_IDS: _no_checksum,
}


@pytest.mark.parametrize("which", list(NO_RULE_ROWS), ids=[r.value for r in NO_RULE_ROWS])
def test_ac3_no_rule_satisfies_row(which: TierRow) -> None:
    without = NO_RULE_ROWS[which](synthetic_deep())
    assert tier(without).tier is not Tier.DEEP

    stated = dataclasses.replace(without, no_rules=(no_rule(which.value),))
    found = tier(stated)
    assert found.tier is Tier.DEEP
    r = next(x for x in found.rows if x.row is which)
    assert r.depth is Depth.DEEP
    assert r.missing is None
    assert "Stated: The country has no" in r.basis
    assert "(to verify)" not in r.basis

    pending = dataclasses.replace(without, no_rules=(no_rule(which.value, LATER),))
    open_item = tier(pending)
    assert open_item.tier is Tier.DEEP
    assert open_item.facts_to_verify == found.facts_to_verify + 1
    assert open_item.facts_verified == found.facts_verified - 1
    r = next(x for x in open_item.rows if x.row is which)
    assert r.basis.endswith("(to verify)")


@pytest.mark.parametrize(
    "which", [r for r in TierRow if r not in NO_RULE_ROWS], ids=lambda r: r.value
)
def test_no_rule_does_not_stand_in_for_rows_that_always_exist(which: TierRow) -> None:
    strip, destination, _ = STRIPS[which]
    pack = dataclasses.replace(strip(synthetic_deep()), no_rules=(no_rule(which.value),))
    assert tier(pack, destination).tier is not Tier.DEEP


def test_no_rule_of_another_member_state_does_not_count() -> None:
    without = dataclasses.replace(synthetic_deep(), realisation=None)
    elsewhere = NoRule(
        code="NO_FX_RULE",
        topic="proceeds",
        statement="No proceeds rule.",
        member_state="NL",
        provenance=SOURCE,
    )
    pack = dataclasses.replace(without, no_rules=(elsewhere,), member_state="DE")
    assert tier(pack).tier is not Tier.DEEP
    assert tier(dataclasses.replace(pack, member_state="NL")).tier is Tier.DEEP


def test_real_data_wins_over_a_no_rule() -> None:
    pack = dataclasses.replace(synthetic_deep(), no_rules=(no_rule("proceeds"),))
    proceeds = next(r for r in tier(pack).rows if r.row is TierRow.PROCEEDS)
    assert proceeds.basis == "Proceeds rule: 1 dated periods."


# ---------------------------------------------------------------------------------------------
# NoRule: the fact, its key, the EU narrowing and the contents check


def test_no_rule_topics_are_the_tier_rows() -> None:
    assert tuple(r.value for r in TierRow) == NO_RULE_TOPICS


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"code": "no_fx"}, "UPPER_SNAKE"),
        ({"topic": "tariff"}, "tier row"),
        ({"statement": " No rule."}, "trimmed"),
        ({"statement": ""}, "trimmed"),
        ({"member_state": "nl"}, "ISO alpha-2"),
    ],
)
def test_no_rule_validates(changes: dict[str, object], message: str) -> None:
    values: dict[str, object] = {
        "code": "NO_FX_RULE",
        "topic": "proceeds",
        "statement": "No proceeds rule.",
        "provenance": SOURCE,
    }
    values.update(changes)
    with pytest.raises(ValueError, match=message):
        NoRule(**values)  # type: ignore[arg-type]


def test_no_rule_is_a_keyed_fact_after_every_other_one() -> None:
    pack = synthetic_deep()
    before = list(pack.keyed_facts())
    stated = dataclasses.replace(
        pack,
        no_rules=(
            no_rule("proceeds", code="NO_FX_RULE"),
            dataclasses.replace(
                no_rule("incentives", LATER, code="NO_INCENTIVE"),
                effective_from=date(2026, 1, 1),
            ),
        ),
    )
    after = list(stated.keyed_facts())
    assert after[: len(before)] == before
    assert [k for k, _ in after[len(before) :]] == [
        "no_rule:NO_FX_RULE",
        "no_rule:NO_INCENTIVE:2026-01-01..",
    ]
    assert list(stated.facts())[-2:] == list(stated.no_rules)


def test_every_real_pack_keeps_its_fact_keys() -> None:
    for pack in PACKS:
        assert pack.no_rules == ()
        assert not any(k.startswith("no_rule:") for k, _ in pack.keyed_facts())


def test_narrowed_pack_keeps_union_and_own_no_rules() -> None:
    union = no_rule("proceeds", code="NO_FX_RULE")
    nl = dataclasses.replace(no_rule("incentives", code="NO_INCENTIVE"), member_state="NL")
    de = dataclasses.replace(no_rule("incentives", code="NO_INCENTIVE"), member_state="DE")
    eu = dataclasses.replace(get_pack("EU"), no_rules=(union, nl, de))
    assert eu.narrowed_to("NL").no_rules == (union, nl)


def test_contents_check_covers_no_rules() -> None:
    no_scheme = dataclasses.replace(synthetic_deep(), realisation=None)
    good = dataclasses.replace(no_scheme, no_rules=(no_rule("proceeds"),))
    assert problems(good) == []
    twice = dataclasses.replace(no_scheme, no_rules=(no_rule("proceeds"), no_rule("proceeds")))
    assert no_rule_problems(twice) == ["ZZ no_rule NO_PROCEEDS: code listed twice"]
    assert "ZZ no_rule NO_PROCEEDS: code listed twice" in problems(twice)
    other_state = dataclasses.replace(no_rule("proceeds"), member_state="NL")
    both = dataclasses.replace(get_pack("EU"), no_rules=(no_rule("proceeds"), other_state))
    assert no_rule_problems(both) == []
    agent = NoRule(
        code="NO_AGENT",
        topic="proceeds",
        statement="Ask your agent.",
        provenance=SOURCE,
    )
    found = no_rule_problems(dataclasses.replace(no_scheme, no_rules=(agent,)))
    assert found == ["ZZ no_rule NO_AGENT: statement is empty, untrimmed or says 'agent' or 'TODO'"]


# A NoRule beside data of the kind it says doesn't exist (partial, Standard-level data).
PARTIAL: dict[TierRow, Strip] = {
    TierRow.REGISTRATIONS: _no_validator,
    TierRow.INVOICE_TAX: _no_evidence,
    TierRow.PROCEEDS: _deadline_only,
    TierRow.INCENTIVES: _no_rules,
}


@pytest.mark.parametrize("which", list(PARTIAL), ids=[r.value for r in PARTIAL])
def test_no_rule_does_not_upgrade_partial_data(which: TierRow) -> None:
    partial = PARTIAL[which](synthetic_deep())
    stated = dataclasses.replace(partial, no_rules=(no_rule(which.value),))
    found = tier(stated)
    assert found.tier is Tier.STANDARD
    gap = row(found, which)
    assert gap.depth is Depth.STANDARD
    assert gap.missing is not None
    assert "Stated" not in gap.basis
    assert no_rule_contradicts(stated, stated.no_rules[0])
    message = f"ZZ no_rule NO_{which.value.upper()}: NoRule contradicts the pack's data on {which}"
    assert message in problems(stated)


def test_no_rule_beside_numbering_rules_is_flagged() -> None:
    stated = dataclasses.replace(synthetic_deep(), no_rules=(no_rule("fiscal_year_numbering"),))
    assert row(tier(stated), TierRow.FISCAL_YEAR_NUMBERING).basis.startswith("Fiscal year from")
    assert no_rule_problems(stated) == [
        "ZZ no_rule NO_FISCAL_YEAR_NUMBERING: NoRule contradicts the pack's data on"
        " fiscal_year_numbering"
    ]


def test_no_rule_on_tax_ids_sits_beside_tax_ids_without_a_check_digit() -> None:
    stated = dataclasses.replace(_no_checksum(synthetic_deep()), no_rules=(no_rule("tax_ids"),))
    assert row(tier(stated), TierRow.TAX_IDS).depth is Depth.DEEP
    assert no_rule_problems(stated) == []


def test_member_state_no_rule_meets_only_its_own_and_union_data() -> None:
    nl_treatment = dataclasses.replace(synthetic_deep().tax_treatments[0], member_state="NL")
    pack = dataclasses.replace(synthetic_deep(), tax_treatments=(nl_treatment,))
    de = dataclasses.replace(no_rule("invoice_tax"), member_state="DE")
    assert not no_rule_contradicts(pack, de)
    assert no_rule_contradicts(pack, no_rule("invoice_tax"))


@pytest.mark.parametrize(
    "topic", sorted(set(TierRow) - ROWS_A_NO_RULE_MEETS), ids=lambda r: r.value
)
def test_contents_check_flags_no_rule_topics_no_row_reads(topic: TierRow) -> None:
    stated = dataclasses.replace(synthetic_deep(), no_rules=(no_rule(topic.value),))
    assert no_rule_problems(stated) == [
        f"ZZ no_rule NO_{topic.value.upper()}: no tier row reads a NoRule on {topic}"
    ]


def test_rows_a_no_rule_meets() -> None:
    assert set(NO_RULE_ROWS) == ROWS_A_NO_RULE_MEETS


# ---------------------------------------------------------------------------------------------
# AC4


def _items(pack: CountryPack) -> int:
    windows = sum(
        len(p.windows) + sum(len(t.windows) for t in p.claim_types) for p in pack.incentive_programs
    )
    periods = len(pack.realisation.periods) if pack.realisation is not None else 0
    return (
        len(list(pack.keyed_facts()))
        + len(pack.incentive_programs)
        + windows
        + periods
        + len(pack.parameters)
    )


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_ac4_verification_counts_add_up(pack: CountryPack) -> None:
    found = tier_of(pack)
    assert found.facts_verified >= 0
    assert found.facts_to_verify >= 0
    assert found.facts_verified + found.facts_to_verify == _items(pack)
    keyed_open = sum(1 for _, f in pack.keyed_facts() if f.status is FactStatus.TO_VERIFY)
    assert found.facts_to_verify >= keyed_open


def test_ac4_member_state_counts_add_up() -> None:
    for code in ("DE", "NL", "XI"):
        pack = get_pack(code)
        found = tier_of(pack)
        assert found.facts_verified + found.facts_to_verify == _items(pack)


def test_ac4_what_counts_as_to_verify() -> None:
    pack = synthetic_deep()
    base = tier(pack)
    assert (base.facts_verified, base.facts_to_verify) == (_items(pack), 0)
    programme = pack.incentive_programs[0]
    unsure = dataclasses.replace(
        pack,
        incentive_programs=(
            dataclasses.replace(
                programme,
                verified=False,
                verify="Check the dates.",
                windows=(
                    dataclasses.replace(programme.windows[0], verified=False, verify="Check it."),
                ),
            ),
        ),
        parameters=(
            PackParameter("rate", "Rate", "2", URL, verify="Check the rate."),
            PackParameter("cap", "Cap", "10", URL),
        ),
        realisation=dataclasses.replace(
            pack.realisation,  # type: ignore[arg-type]
            periods=(RealisationPeriod(9, "invoice date", URL, verify="Check the start."),),
        ),
        tax_treatments=tuple(dataclasses.replace(t, provenance=LATER) for t in pack.tax_treatments),
    )
    found = tier(unsure)
    # Programme, window, period, one parameter and one treatment are open; the other parameter
    # is not.
    assert found.facts_to_verify == 5
    # Programmes and windows follow `make verify-report`: only `verified=False` is open.
    noted = dataclasses.replace(
        pack,
        incentive_programs=(dataclasses.replace(programme, verify="A note, still verified."),),
    )
    assert tier(noted).facts_to_verify == 0
    assert found.facts_verified + found.facts_to_verify == _items(unsure)


# ---------------------------------------------------------------------------------------------
# AC6


def test_ac6_assert_deep_message() -> None:
    assert_deep("IN")
    found = tier_of(get_pack("JP"))
    assert found.tier is not Tier.DEEP
    with pytest.raises(AssertionError) as raised:
        assert_deep("JP")
    message = str(raised.value)
    assert message.startswith(f"JP pack (JP) is {found.tier.value}, not deep")
    gaps = [r for r in found.rows if r.missing]
    assert gaps
    for r in gaps:
        assert f"{r.row.value} ({r.depth.value}): {r.missing}" in message
    deep_rows = [r.row.value for r in found.rows if r.missing is None]
    assert not any(f"- {name} (" in message for name in deep_rows)


def test_ac6_assert_deep_on_a_member_state_names_the_eu_pack() -> None:
    if tier_of(get_pack("DE")).tier is Tier.DEEP:
        assert_deep("DE")
        return
    with pytest.raises(AssertionError, match=r"^DE pack \(EU\) is "):
        assert_deep("DE")


# ---------------------------------------------------------------------------------------------
# Destination rule packs (`app/rules/starter/packs/`), looked up by the service


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("US", True),
        ("EU", True),
        ("DE", True),
        ("AE", True),
        ("KR", True),
        ("JP", False),
        ("IN", True),
        ("MX", False),
        ("_global", False),
    ],
)
def test_destination_rule_pack_lookup(code: str, expected: bool) -> None:
    assert has_destination_rule_pack(get_pack(code)) is expected


# ---------------------------------------------------------------------------------------------
# Regression guard: today's packs never lose depth on a tier row (`tests/packs/pack_baseline.py`)


@pytest.mark.parametrize("code", sorted(ROW_FLOOR))
def test_todays_packs_never_drop_a_row(code: str) -> None:
    found = {r.row: r.depth for r in tier_of(get_pack(code)).rows}
    floor = ROW_FLOOR[code]
    dropped = {
        row.value: (floor.get(row, Depth.BASIC).value, depth.value)
        for row, depth in found.items()
        if RANK[depth] < RANK[floor.get(row, Depth.BASIC)]
    }
    assert not dropped, f"{code}: rows below their floor (floor, now): {dropped}"


def test_the_row_floor_covers_todays_packs() -> None:
    assert set(ROW_FLOOR) == TODAY
