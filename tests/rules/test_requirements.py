"""Required documents from rule packs: fact permutations, determinism, dependencies (M4)."""

from __future__ import annotations

import random
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.constants import TradeDirection
from app.core.rules_constants import (
    DependencyKind,
    Provider,
    RequirementLevel,
    RequirementStage,
    RuleProvider,
    RuleSide,
)
from app.rules.requirements import (
    DependencySpec,
    PackSnapshot,
    RequiredDocument,
    RuleConditions,
    RuleSpec,
    ShipmentFacts,
    find_dependency_cycle,
    match_conditions,
    pack_problems,
    required_documents,
    resolve_provider,
    rule_applies_to_lane,
)
from app.rules.starter import starter_check_rules, starter_packs, starter_snapshots

PACKS = starter_snapshots()
REACH_OR = "REG_REACH_ONLY_REPRESENTATIVE"  # #132


def facts(**overrides: Any) -> ShipmentFacts:
    base: dict[str, Any] = {
        "origin_country": "IN",
        "destination_country": "DE",
        "transport_mode": "sea",
        "incoterm": "FOB",
        "payment_method": "advance",
    }
    base.update(overrides)
    return ShipmentFacts.model_validate(base)


def codes(docs: list[RequiredDocument]) -> set[str]:
    return {d.document_type_code for d in docs}


def by_code(docs: list[RequiredDocument]) -> dict[str, RequiredDocument]:
    return {d.document_type_code: d for d in docs}


# ---------------------------------------------------------------- starter packs


def test_starter_packs_load_and_are_publishable() -> None:
    packs = starter_packs()
    assert [p.code for p in packs] == [
        "AU",
        "BR",
        "CA",
        "CN",
        "EG",
        "EU",
        "GB",
        "GCC",
        "IN",
        "KE",
        "KR",
        "NG",
        "US",
        "_global",
    ]
    for pack in packs:
        assert pack_problems(pack.rules, pack.dependencies) == []
        assert all(r.source_citation for r in pack.rules), pack.code
        if pack.code != "_global":
            assert all(r.side is RuleSide.DESTINATION for r in pack.rules)
    assert len(starter_check_rules()) >= 30


def test_dg_chemicals_to_eu() -> None:
    docs = required_documents(
        facts(
            hs_codes=["2914.11"],
            product_categories=["chemicals"],
            product_flags=["dangerous_goods"],
            incoterm="CIF",
            payment_method="lc_sight",
        ),
        PACKS,
    )
    found = by_code(docs)
    assert codes(docs) == {
        "CI", "PL", "SI", "VGM", "BL", "EXPORT_DECL", "INS", "DRAFT",
        "DGD", "SDS", "ENS", "REACH_CONF", "REG_REACH_ONLY_REPRESENTATIVE",
    }  # fmt: skip
    assert found["DRAFT"].level is RequirementLevel.CONDITIONAL
    sds = found["SDS"]
    assert [h.rule_key for h in sds.reasons] == ["eu.sds.reach", "global.sds"]
    assert sds.provider is Provider.SUPPLIER
    assert any("REACH Annex II" in note for note in sds.notes)
    assert found["REACH_CONF"].provider is Provider.BUYER
    assert found["ENS"].provider is Provider.CARRIER
    assert found["INS"].provider is Provider.INSURER


def test_pharma_api_to_eu_by_air_needs_written_confirmation() -> None:
    docs = required_documents(
        facts(
            destination_country="NL",
            transport_mode="air",
            product_categories=["pharma"],
            product_flags=["pharma_api"],
        ),
        PACKS,
    )
    found = by_code(docs)
    assert {"API_WC", "COA", "GMP_CERT", "AWB", "CI", "PL", "EXPORT_DECL"} <= codes(docs)
    assert not {"SI", "VGM", "BL", "ENS"} & codes(docs)
    wc = found["API_WC"]
    assert wc.provider is Provider.AUTHORITY
    assert wc.level is RequirementLevel.MANDATORY
    assert wc.needed_by_stage is RequirementStage.PLANNING
    assert wc.sources == ["Directive 2001/83/EC Art. 46b(2)(b)"]
    assert "destination NL is in EU" in wc.reasons[0].matched


def test_spices_to_gcc() -> None:
    docs = required_documents(
        facts(
            destination_country="AE",
            hs_codes=["09093129"],
            product_categories=["agri"],
            product_flags=["plant_origin", "food"],
            incoterm="CFR",
            payment_method="dp",
        ),
        PACKS,
    )
    found = by_code(docs)
    assert {"COO", "PHYTO", "COA", "HEALTH", "DRAFT"} <= codes(docs)
    assert "HALAL" not in codes(docs)
    # Global PHYTO is conditional; the GCC spice rule makes it mandatory.
    assert found["PHYTO"].level is RequirementLevel.MANDATORY
    assert [h.pack_code for h in found["PHYTO"].reasons] == ["GCC", "_global"]
    assert found["DRAFT"].level is RequirementLevel.MANDATORY
    assert "HS 09093129 is within 0904-0910" in found["COA"].reasons[0].matched
    # The CI picks up the GCC attestation note but stays ours to provide.
    assert found["CI"].provider is Provider.US
    assert any("attested" in note for note in found["CI"].notes)


def test_animal_origin_food_to_gcc_needs_halal() -> None:
    docs = required_documents(
        facts(destination_country="SA", product_flags=["animal_origin", "food"]), PACKS
    )
    assert {"HALAL", "HEALTH"} <= codes(docs)


@pytest.mark.parametrize(
    ("preference", "has", "lacks"),
    [(True, {"COO_PREF"}, {"COO"}), (False, {"COO"}, {"COO_PREF"})],
)
def test_textiles_to_korea_follow_the_preference_claim(
    preference: bool, has: set[str], lacks: set[str]
) -> None:
    docs = required_documents(
        facts(
            destination_country="KR",
            hs_codes=["520523"],
            product_categories=["textiles"],
            preference_claimed=preference,
        ),
        PACKS,
    )
    assert has <= codes(docs)
    assert not lacks & codes(docs)


def test_childrens_textiles_to_korea_need_kc() -> None:
    docs = required_documents(
        facts(destination_country="KR", hs_codes=["6111.20"], product_flags=["childrens_product"]),
        PACKS,
    )
    assert "KC_CERT" in codes(docs)


def test_engineering_to_usa() -> None:
    docs = required_documents(
        facts(
            destination_country="US",
            hs_codes=["7318.15"],
            product_categories=["engineering"],
            packing_materials=["wood"],
        ),
        PACKS,
    )
    found = by_code(docs)
    assert {"ISF", "MILL_CERT", "COO", "FUMIG"} <= codes(docs)
    assert found["ISF"].provider is Provider.BUYER
    assert found["FUMIG"].level is RequirementLevel.MANDATORY  # US rule beats global conditional
    assert found["COO"].level is RequirementLevel.CONDITIONAL


def test_import_direction_swaps_seller_and_buyer() -> None:
    docs = required_documents(
        facts(
            trade_direction="import",
            origin_country="CN",
            destination_country="US",
            hs_codes=["8481.80"],
        ),
        PACKS,
    )
    found = by_code(docs)
    assert found["CI"].provider is Provider.SUPPLIER
    assert found["ISF"].provider is Provider.US
    assert "IMPORT_DECL" in found
    assert "EXPORT_DECL" not in found


def test_no_jurisdiction_pack_means_global_baseline_only() -> None:
    docs = required_documents(facts(destination_country="JP"), PACKS)
    assert codes(docs) == {"CI", "PL", "SI", "VGM", "BL", "EXPORT_DECL"}


# ---------------------------------------------------------------- changing facts (M4 acceptance)


@pytest.mark.parametrize(
    ("change", "added", "removed"),
    [
        ({"destination_country": "AE"}, {"COO"}, {"ENS", "REACH_CONF", REACH_OR}),
        (
            {"destination_country": "US"},
            {"ISF", "REF_ISF_TRANSACTION_NUMBER", "UFLPA_TRACE"},
            {"ENS", "REACH_CONF", REACH_OR},
        ),
        ({"payment_method": "lc_sight"}, {"DRAFT"}, set()),
        ({"payment_method": "da"}, {"DRAFT"}, set()),
        ({"incoterm": "CIP"}, {"INS"}, set()),
        ({"transport_mode": "air"}, {"AWB"}, {"SI", "VGM", "BL", "ENS"}),
        ({"transport_mode": "road"}, {"CMR"}, {"SI", "VGM", "BL", "ENS"}),
        ({"preference_claimed": True}, {"COO_PREF"}, set()),
        ({"packing_materials": ["mixed"]}, {"FUMIG"}, set()),
        ({"product_flags": ["organic"]}, {"ORGANIC_COI"}, set()),
        ({"trade_direction": "import"}, {"IMPORT_DECL"}, {"EXPORT_DECL"}),
    ],
)
def test_changing_one_fact_changes_exactly_what_the_rules_say(
    change: dict[str, Any], added: set[str], removed: set[str]
) -> None:
    base = facts(product_categories=["chemicals"])
    before = codes(required_documents(base, PACKS))
    after = codes(
        required_documents(ShipmentFacts.model_validate({**base.model_dump(), **change}), PACKS)
    )
    assert after - before == added
    assert before - after == removed


def test_recomputing_is_deterministic_under_any_input_order() -> None:
    f = facts(
        destination_country="AE",
        hs_codes=["0904.11", "0910.30"],
        product_flags=["plant_origin", "food", "dangerous_goods"],
        incoterm="CIF",
        payment_method="lc_usance",
        packing_materials=["wood"],
    )
    expected = required_documents(f, PACKS)
    rng = random.Random(7)
    for _ in range(20):
        packs = [
            p.model_copy(
                update={
                    "rules": rng.sample(p.rules, len(p.rules)),
                    "dependencies": rng.sample(p.dependencies, len(p.dependencies)),
                }
            )
            for p in rng.sample(PACKS, len(PACKS))
        ]
        assert required_documents(f, packs) == expected


def test_prerequisites_come_before_the_documents_that_need_them() -> None:
    docs = required_documents(
        facts(product_flags=["dangerous_goods"], incoterm="CIF", preference_claimed=True), PACKS
    )
    position = {d.document_type_code: i for i, d in enumerate(docs)}
    for doc in docs:
        for dep in doc.depends_on:
            if dep.required:
                assert position[dep.document_type_code] < position[doc.document_type_code]
    bl = by_code(docs)["BL"]
    assert [(d.document_type_code, d.kind, d.required) for d in bl.depends_on] == [
        ("SI", DependencyKind.NEEDS_ISSUED, True)
    ]


# ---------------------------------------------------------------- engine mechanics


def rule(key: str, code: str, **kw: Any) -> RuleSpec:
    data: dict[str, Any] = {
        "rule_key": key,
        "name": key,
        "document_type_code": code,
        "provider": "seller",
        "needed_by_stage": "docs",
    }
    data.update(kw)
    return RuleSpec.model_validate(data)


def test_unmet_dependency_is_reported_not_added() -> None:
    pack = PackSnapshot(
        pack_code="T",
        jurisdiction="_global",
        rules=[rule("t.ectn", "ECTN_X")],
        dependencies=[
            DependencySpec(document_type_code="ECTN_X", depends_on_type_code="FREIGHT_INV")
        ],
    )
    [doc] = required_documents(facts(), [pack])
    assert doc.depends_on[0].required is False
    assert doc.name == "ECTN_X"  # unknown codes fall back to the code


def test_inactive_rules_are_ignored() -> None:
    pack = PackSnapshot(
        pack_code="T", jurisdiction="_global", rules=[rule("t.a", "CI", is_active=False)]
    )
    assert required_documents(facts(), [pack]) == []


def test_provider_comes_from_the_highest_priority_rule_then_specificity() -> None:
    packs = [
        PackSnapshot(
            pack_code="A",
            jurisdiction="_global",
            rules=[rule("a.coo", "COO", provider="authority")],
        ),
        PackSnapshot(
            pack_code="DE",
            jurisdiction="DE",
            rules=[rule("de.coo", "COO", provider="supplier", side="destination")],
        ),
    ]
    [doc] = required_documents(facts(), packs)
    assert doc.provider is Provider.SUPPLIER  # same priority: the destination pack wins
    packs[0] = packs[0].model_copy(
        update={"rules": [rule("a.coo", "COO", provider="authority", priority=1)]}
    )
    [doc] = required_documents(facts(), packs)
    assert doc.provider is Provider.AUTHORITY


def test_stage_is_the_earliest_and_lead_time_the_longest() -> None:
    pack = PackSnapshot(
        pack_code="T",
        jurisdiction="_global",
        rules=[
            rule("t.a", "COA", needed_by_stage="customs", lead_time_days=2),
            rule("t.b", "COA", needed_by_stage="booking", lead_time_days=9, level="conditional"),
        ],
    )
    [doc] = required_documents(facts(), [pack])
    assert doc.needed_by_stage is RequirementStage.BOOKING
    assert doc.lead_time_days == 9
    assert doc.level is RequirementLevel.MANDATORY


@pytest.mark.parametrize(
    ("side", "origin", "destination", "applies"),
    [
        ("destination", "IN", "DE", True),
        ("destination", "DE", "IN", False),
        ("origin", "DE", "IN", True),
        ("origin", "IN", "DE", False),
        ("any", "IN", "DE", True),
        ("any", "DE", "IN", True),
        ("any", "IN", "US", False),
    ],
)
def test_lane_applicability(side: str, origin: str, destination: str, applies: bool) -> None:
    pack = PackSnapshot(pack_code="EU", jurisdiction="EU")
    r = rule("xx", "CI", side=side)
    f = facts(origin_country=origin, destination_country=destination)
    assert rule_applies_to_lane(pack, r, f) is applies


@pytest.mark.parametrize(
    ("conditions", "overrides", "matches"),
    [
        ({}, {}, True),
        ({"trade_directions": ["import"]}, {}, False),
        ({"origin_countries": ["in"]}, {}, True),
        ({"origin_regions": ["EU"]}, {}, False),
        ({"destination_countries": ["FR"]}, {}, False),
        ({"destination_regions": ["EU", "GCC"]}, {}, True),
        ({"hs_prefixes": ["52"]}, {"hs_codes": ["520523"]}, True),
        ({"hs_prefixes": ["5205"]}, {"hs_codes": ["520611"]}, False),
        ({"hs_prefixes": ["0904-0910"]}, {"hs_codes": ["0909.31"]}, True),
        ({"hs_prefixes": ["0904-0910"]}, {"hs_codes": ["0911.00"]}, False),
        ({"hs_prefixes": ["50-63"]}, {"hs_codes": ["6305.33"]}, True),
        ({"hs_prefixes": ["52"]}, {}, False),
        ({"product_categories": ["textiles"]}, {"product_categories": ["textiles"]}, True),
        ({"product_categories": ["textiles"]}, {}, False),
        ({"product_flags_any": ["organic"]}, {"product_flags": ["organic"]}, True),
        ({"product_flags_none": ["dangerous_goods"]}, {}, True),
        (
            {"product_flags_none": ["dangerous_goods"]},
            {"product_flags": ["dangerous_goods"]},
            False,
        ),
        ({"packing_materials": ["wood"]}, {"packing_materials": ["non_wood"]}, False),
        ({"payment_methods": ["lc_sight"]}, {"payment_method": None}, False),
        ({"incoterms": ["cif"]}, {"incoterm": "cif"}, True),
        ({"incoterms": ["CIF"]}, {"incoterm": None}, False),
        ({"transport_modes": ["air"]}, {}, False),
        ({"lc_present": True}, {"payment_method": "lc_usance"}, True),
        ({"lc_present": True}, {"payment_method": "lc_usance", "lc_present": False}, False),
        ({"lc_present": False}, {}, True),
        ({"lc_present": True}, {"lc_present": True}, True),
        ({"preference_claimed": False}, {}, True),
        ({"preference_claimed": True}, {}, False),
    ],
)
def test_conditions(conditions: dict[str, Any], overrides: dict[str, Any], matches: bool) -> None:
    result = match_conditions(RuleConditions.model_validate(conditions), facts(**overrides))
    assert (result is not None) is matches
    if result is not None:
        assert result  # always explains itself


def test_provider_resolution() -> None:
    assert resolve_provider(RuleProvider.SELLER, TradeDirection.EXPORT) is Provider.US
    assert resolve_provider(RuleProvider.SELLER, TradeDirection.IMPORT) is Provider.SUPPLIER
    assert resolve_provider(RuleProvider.BUYER, TradeDirection.EXPORT) is Provider.BUYER
    assert resolve_provider(RuleProvider.BUYER, TradeDirection.IMPORT) is Provider.US
    assert resolve_provider(RuleProvider.BROKER, TradeDirection.IMPORT) is Provider.BROKER


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "conditions",
    [
        {"destination_regions": ["MARS"]},
        {"hs_prefixes": ["9"]},
        {"hs_prefixes": ["0910-0904"]},
        {"hs_prefixes": ["09-0910"]},
        {"origin_countries": ["IND"]},
        {"payment_methods": ["barter"]},
        {"unknown": True},
    ],
)
def test_bad_conditions_are_rejected(conditions: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RuleConditions.model_validate(conditions)


@pytest.mark.parametrize(
    "overrides",
    [
        {"hs_codes": ["52"]},
        {"hs_codes": ["abcd"]},
        {"origin_country": "India"},
        {"transport_mode": "pipe"},
    ],
)
def test_bad_facts_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        facts(**overrides)


def test_facts_normalise_codes() -> None:
    f = facts(origin_country="in", hs_codes=["5205.23-10"], incoterm="fob")
    assert (f.origin_country, f.hs_codes, f.incoterm) == ("IN", ["52052310"], "FOB")


def test_pack_problems() -> None:
    deps = [
        DependencySpec(document_type_code="A1", depends_on_type_code="B1"),
        DependencySpec(document_type_code="B1", depends_on_type_code="C1"),
        DependencySpec(document_type_code="C1", depends_on_type_code="A1"),
    ]
    problems = pack_problems([rule("xx", "CI"), rule("xx", "PL")], deps)
    assert problems == [
        "Two rules use the same key: xx.",
        "Document dependencies form a loop: A1 -> B1 -> C1 -> A1.",
    ]
    assert find_dependency_cycle(deps[:2]) is None
    with pytest.raises(ValidationError, match="depend on itself"):
        DependencySpec(document_type_code="CI", depends_on_type_code="CI")
    with pytest.raises(ValidationError):
        PackSnapshot(pack_code="X", jurisdiction="Europe")


def test_cyclic_packs_still_return_every_document() -> None:
    pack = PackSnapshot(
        pack_code="T",
        jurisdiction="_global",
        rules=[rule("t.a", "AA"), rule("t.b", "BB")],
        dependencies=[
            DependencySpec(document_type_code="AA", depends_on_type_code="BB"),
            DependencySpec(document_type_code="BB", depends_on_type_code="AA"),
        ],
    )
    assert [d.document_type_code for d in required_documents(facts(), [pack])] == ["AA", "BB"]


def test_region_jurisdictions_match_members() -> None:
    from app.rules.regions import in_jurisdiction, is_valid_jurisdiction

    assert in_jurisdiction("FR", "EU")
    assert not in_jurisdiction("CH", "EU")
    assert in_jurisdiction("KR", "KR")
    assert in_jurisdiction("ZZ", "_global")
    assert is_valid_jurisdiction("GCC")
    assert is_valid_jurisdiction("JP")
    assert not is_valid_jurisdiction("Europe")
