"""Starter FTA rules of origin (#153): the shipped agreement files load, carry their provenance,
stay in the target HS chapters, and each evaluates one worked example as its product-specific rule
says. Hermetic: reads the YAML files, no database."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.core.rules_constants import FactStatus
from app.rules.origin.engine import NoRuleError, evaluate
from app.rules.origin.loader import load_agreements, production_agreements
from app.rules.origin.model import Agreement, MaterialInput, OriginRule, OriginStatus, RvcMethod

STARTER = {
    "RCEP",
    "EU-JP-EPA",
    "GB-JP-CEPA",
    "EU-VN-FTA",
    "EU-KR-FTA",
    "IN-EFTA-TEPA",
    "USMCA",
    "CPTPP",
}
# India's agreement codes, fixed by #645 so origin worksheets meet the certificate forms.
INDIA_CODES = {
    "IN-AE-CEPA",
    "IN-AU-ECTA",
    "IN-GB-CETA",
    "IN-EFTA-TEPA",
    "ASEAN-IN-TIG",
    "SAFTA",
    "APTA",
    "IN-JP-CEPA",
    "IN-KR-CEPA",
    "GSP",
}
TARGET_CHAPTERS = set(range(25, 41)) | set(range(50, 64)) | {72, 73, 84, 85}
PRICE = Decimal("1000")


def get(code: str) -> Agreement:
    agreement = production_agreements().get(code)
    assert agreement is not None, code
    return agreement


def inp(hs: str, value: str, origin: str | None = "CN") -> MaterialInput:
    return MaterialInput(hs_code=hs, origin=origin, value=Decimal(value))


# ---------------------------------------------------------------- AC1: they load and validate


def test_ac1_at_least_five_starter_agreements_load() -> None:
    codes = {a.code for a in load_agreements().all()}
    assert codes >= STARTER
    assert len(STARTER) >= 5


@pytest.mark.parametrize("code", sorted(STARTER))
def test_ac1_each_lists_parties_de_minimis_rvc_cumulation_and_psrs(code: str) -> None:
    a = get(code)
    assert len(a.parties) >= 2
    assert a.de_minimis_pct > 0
    assert a.rvc_method in set(RvcMethod)
    assert isinstance(a.cumulation, list)
    assert a.psr
    assert a.effective_from.year >= 2011


@pytest.mark.parametrize("code", sorted(STARTER))
def test_ac1_psrs_only_cover_the_target_chapters(code: str) -> None:
    for line in get(code).psr:
        assert int(line.hs_prefix[:2]) in TARGET_CHAPTERS, (code, line.hs_prefix)


def test_ac1_india_agreements_use_the_fixed_codes() -> None:
    indian = [a for a in production_agreements().all() if "IN" in a.parties]
    assert indian
    assert {a.code for a in indian} <= INDIA_CODES


def test_ac1_the_synthetic_agreement_stays_out_of_production() -> None:
    assert production_agreements().get("SYNTH-FTA") is None


# ---------------------------------------------------------------- AC3: provenance


@pytest.mark.parametrize("code", sorted(STARTER))
def test_ac3_each_cites_an_official_https_source_with_a_read_date(code: str) -> None:
    a = get(code)
    # Not verified by a qualified person yet (ADR 0250 §9): to_verify with a note saying what.
    assert a.status is FactStatus.TO_VERIFY
    assert a.verify
    assert "https://" in (a.source_citation or "")
    assert re.search(r"read \d{4}-\d{2}-\d{2}", a.source_citation or "")


# ---------------------------------------------------------------- AC2: one worked example each


@dataclass(frozen=True)
class Example:
    code: str
    hs: str
    rule: OriginRule
    passing: list[MaterialInput]
    failing: list[MaterialInput]


EXAMPLES = [
    # RCEP Annex 3A 2905.11 (methanol): CTH or RVC40. Natural gas from heading 2711 shifts
    # heading; methanol bought in from the US (same heading) at 70 % of the price fails both.
    Example(
        "RCEP",
        "290511",
        OriginRule.CTH_OR_RVC,
        passing=[inp("271121", "700", "US")],
        failing=[inp("290511", "700", "US")],
    ),
    # EU-JP Annex 3-B 2906.11 (menthol): CTSH. Another subheading passes; non-originating
    # menthol worth 20 % of the price is over the 10 % tolerance.
    Example(
        "EU-JP-EPA",
        "290611",
        OriginRule.CTSH,
        passing=[inp("330129", "600", "IN")],
        failing=[inp("290611", "200", "IN"), inp("330129", "300", "IN")],
    ),
    # UK-Japan Annex 3-B 73.03 (cast-iron tubes): CTH. Pig iron (72.01) passes; cast-iron
    # tubes from China worth 25 % fail.
    Example(
        "GB-JP-CEPA",
        "730300",
        OriginRule.CTH,
        passing=[inp("720110", "500")],
        failing=[inp("730300", "250"), inp("720110", "300")],
    ),
    # EU-VN Annex II 8482 (bearings): non-originating materials at most 40 % of the ex-works
    # price, i.e. RVC 60. 35 % passes, 45 % fails.
    Example(
        "EU-VN-FTA",
        "848210",
        OriginRule.RVC,
        passing=[inp("722830", "350")],
        failing=[inp("722830", "450")],
    ),
    # EU-Korea Annex II 8504 (transformers): non-originating materials at most 45 % of the
    # ex-works price (RVC 55). Korean parts count as originating; Chinese ones at 50 % fail.
    Example(
        "EU-KR-FTA",
        "850421",
        OriginRule.RVC,
        passing=[inp("850490", "400"), inp("721911", "300", "KR")],
        failing=[inp("850490", "500")],
    ),
    # India-EFTA Appendix 2.A.1 85.44 (insulated wire): CTH or VNM 60 % (RVC 40). Copper wire
    # (74.08) shifts heading; insulated wire bought in at 70 % fails both.
    Example(
        "IN-EFTA-TEPA",
        "854449",
        OriginRule.CTH_OR_RVC,
        passing=[inp("740811", "700")],
        failing=[inp("854449", "700")],
    ),
    # USMCA Annex 4-B 8406.10 (marine steam turbines): change from any other subheading.
    # Parts (8406.90) pass; a turbine of the same subheading from Japan at 15 % fails.
    Example(
        "USMCA",
        "840610",
        OriginRule.CTSH,
        passing=[inp("840690", "600", "JP")],
        failing=[inp("840610", "150", "JP")],
    ),
    # CPTPP Annex 3-D 72.01 (pig iron): change from any other chapter. Iron ore (26.01) passes;
    # pig iron from India (same chapter) at 20 % fails; Australian pig iron is originating.
    Example(
        "CPTPP",
        "720110",
        OriginRule.CC,
        passing=[inp("260111", "500", "IN"), inp("720110", "300", "AU")],
        failing=[inp("720390", "200", "IN")],
    ),
]


def test_every_starter_agreement_has_a_worked_example() -> None:
    assert {e.code for e in EXAMPLES} == STARTER


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.code)
def test_ac2_worked_example_passes_and_fails_as_the_psr_says(example: Example) -> None:
    a = get(example.code)
    psr = a.rule_for(example.hs)
    assert psr is not None
    assert psr.rule is example.rule

    good = evaluate(a, hs_code=example.hs, price=PRICE, inputs=example.passing)
    assert good.status is OriginStatus.PASS, good.explanation
    bad = evaluate(a, hs_code=example.hs, price=PRICE, inputs=example.failing)
    assert bad.status is OriginStatus.FAIL, bad.explanation


def test_ac2_rvc_thresholds_come_from_the_maximum_non_originating_share() -> None:
    # "MaxNOM 40 %" (EU-VN 8482) is RVC 60 build-down; exactly 40 % non-originating passes.
    a = get("EU-VN-FTA")
    psr = a.rule_for("848210")
    assert psr is not None
    assert psr.rvc_pct == Decimal(60)
    edge = evaluate(a, hs_code="848210", price=PRICE, inputs=[inp("722830", "400")])
    assert edge.status is OriginStatus.PASS
    assert edge.rvc_pct == "60.00"


def test_ac2_a_line_the_engine_cannot_state_is_left_out_not_guessed() -> None:
    # RCEP 8481.80 is "CTSH or RVC40", which the engine can't express: no rule, not a wrong one.
    with pytest.raises(NoRuleError):
        evaluate(get("RCEP"), hs_code="848180", price=PRICE, inputs=[inp("848190", "100")])
