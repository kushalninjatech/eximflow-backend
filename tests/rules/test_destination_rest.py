"""Destination requirements for GCC (AE, SA), EG, CN, IN, AU, NG, KE, CA and BR (#133, BM-117,
GLOBAL_PLAN §5.7) in the starter rule packs. Hermetic.

Never asserts the exact set of a pack's rules: only that these rules are there (`>=`).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest

from app.core.rules_constants import (
    FactStatus,
    Provider,
    RequirementKind,
    RequirementStage,
    RuleProvider,
    RuleSide,
)
from app.rules.requirements import RequiredDocument, RuleSpec, ShipmentFacts, required_documents
from app.rules.starter import starter_packs, starter_snapshots
from scripts import verify_report as vr

PACKS = starter_snapshots()
OURS = ("GCC", "EG", "CN", "IN", "AU", "NG", "KE", "CA", "BR")
REGISTER_IDS = {
    "AE-DEST-MOFA-ATTESTATION",
    "SA-DEST-SABER",
    "EG-DEST-ACI",
    "CN-DEST-GACC-FOOD",
    "IN-DEST-BIS-FMCS",
    "IN-DEST-FSSAI",
    "IN-DEST-PQ-PERMIT",
    "AU-DEST-ISPM15",
    "NG-DEST-FORM-M-PAAR",
    "KE-DEST-IDF",
    "CA-DEST-ACI-BN",
    "BR-DEST-OPERADOR-LPCO",
}


def facts(**overrides: Any) -> ShipmentFacts:
    base: dict[str, Any] = {
        "origin_country": "IN",
        "destination_country": "AE",
        "transport_mode": "sea",
        "incoterm": "CIF",
        "payment_method": "advance",
    }
    return ShipmentFacts.model_validate({**base, **overrides})


def import_into(country: str, **overrides: Any) -> ShipmentFacts:
    """An import shipment into `country` (from a country no destination pack covers)."""
    return facts(
        trade_direction="import", origin_country="JP", destination_country=country, **overrides
    )


def rows(f: ShipmentFacts) -> dict[str, RequiredDocument]:
    return {d.document_type_code: d for d in required_documents(f, PACKS)}


def fired(f: ShipmentFacts) -> set[str]:
    return {h.rule_key for d in required_documents(f, PACKS) for h in d.reasons}


def rule(key: str) -> RuleSpec:
    for pack in starter_packs():
        for r in pack.rules:
            if r.rule_key == key:
                return r
    raise AssertionError(f"no starter rule {key}")


def dest_rules() -> list[tuple[str, RuleSpec]]:
    return [
        (p.code, r)
        for p in starter_packs()
        if p.code in OURS
        for r in p.rules
        if r.rule_key.startswith(f"{p.code.lower()}.dest.")
    ]


# ---------------------------------------------------------------- AC1: AE MoFA attestation


def test_ac1_in_to_ae_lists_mofa_attestation_of_ci_and_coo() -> None:
    found = rows(facts(destination_country="AE"))
    assert "gcc.dest.mofa_ci" in {h.rule_key for h in found["CI"].reasons}
    assert "gcc.dest.mofa_coo" in {h.rule_key for h in found["COO"].reasons}
    for key, code in (("gcc.dest.mofa_ci", "CI"), ("gcc.dest.mofa_coo", "COO")):
        r = rule(key)
        assert (r.requirement_kind, r.document_type_code) == (RequirementKind.DOCUMENT, code)
        # The MoFA page: commercial companies registered in eDAS 2.0 (the UAE importer).
        assert r.provider is RuleProvider.BUYER
        assert r.side is RuleSide.DESTINATION
        assert "AED 150" in (r.note or "")
        assert "mofa.gov.ae" in (r.source_citation or "")
    assert rule("gcc.dest.mofa_ci").name == "AE: commercial invoice attested by MoFA"


def test_ac1_mofa_attestation_is_ae_only() -> None:
    for destination in ("SA", "DE"):
        assert not {"gcc.dest.mofa_ci", "gcc.dest.mofa_coo"} & fired(
            facts(destination_country=destination)
        )
    # Leaving the UAE (origin side) doesn't ask for it either.
    assert not {"gcc.dest.mofa_ci", "gcc.dest.mofa_coo"} & fired(
        facts(origin_country="AE", destination_country="IN", trade_direction="export")
    )


def test_ac1_the_existing_ci_row_keeps_its_leading_rule() -> None:
    ci = rows(facts(destination_country="AE"))["CI"]
    keys = [h.rule_key for h in ci.reasons]
    assert keys.index("gcc.ci.attested") < keys.index("gcc.dest.mofa_ci")
    assert ci.provider is Provider.US
    assert ci.needed_by_stage is RequirementStage.DOCS


# ---------------------------------------------------------------- AC2: EG ACID


def test_ac2_in_to_eg_lists_acid_blocking_ready_to_ship_as_to_verify() -> None:
    acid = rows(facts(destination_country="EG"))["REF_ACID"]
    assert acid.requirement_kind is RequirementKind.REFERENCE
    assert acid.reference_label == "ACID"
    assert acid.blocks_stage is RequirementStage.DOCS
    assert acid.provider is Provider.BUYER
    assert acid.fact_status is FactStatus.TO_VERIFY
    assert acid.fact_verify
    # No format check until the ACID's shape is confirmed (a wrong one rejects real ACIDs).
    assert acid.reference_pattern is None


def test_ac2_eg_exporter_cargox_registration() -> None:
    reg = rows(facts(destination_country="EG"))["REG_EG_CARGOX"]
    assert reg.requirement_kind is RequirementKind.REGISTRATION
    assert reg.provider is Provider.US  # the seller, on an export


# ---------------------------------------------------------------- AC3: AU ISPM 15


@pytest.mark.parametrize("packing", [["wood"], ["mixed"], ["non_wood", "wood"]])
def test_ac3_au_with_wooden_packaging_lists_ispm15(packing: list[str]) -> None:
    found = rows(facts(destination_country="AU", packing_materials=packing))
    assert "au.dest.ispm15" in {h.rule_key for h in found["FUMIG"].reasons}


@pytest.mark.parametrize("packing", [[], ["non_wood"]])
def test_ac3_au_without_wood_does_not(packing: list[str]) -> None:
    assert "au.dest.ispm15" not in fired(facts(destination_country="AU", packing_materials=packing))


def test_ac3_ispm15_is_a_document_until_the_wording_is_confirmed() -> None:
    r = rule("au.dest.ispm15")
    assert (r.requirement_kind, r.document_type_code) == (RequirementKind.DOCUMENT, "FUMIG")
    assert r.status is FactStatus.TO_VERIFY
    assert r.verify


def test_ac3_ispm15_is_au_only() -> None:
    assert "au.dest.ispm15" not in fired(
        facts(destination_country="AE", packing_materials=["wood"])
    )


# ---------------------------------------------------------------- AC4: CN GACC registration


def test_ac4_cn_food_shipment_lists_gacc_registration() -> None:
    reg = rows(facts(destination_country="CN", product_flags=["food"]))["REG_GACC_FOOD"]
    assert reg.requirement_kind is RequirementKind.REGISTRATION
    assert reg.registration_type == "GACC_FOOD"
    assert reg.provider is Provider.US
    assert reg.needed_by_stage is RequirementStage.PLANNING


@pytest.mark.parametrize(
    ("on", "key"),
    [(date(2026, 3, 1), "cn.dest.gacc_248"), (date(2026, 12, 10), "cn.dest.gacc_280")],
)
def test_ac4_decree_248_until_decree_280_replaces_it(on: date, key: str) -> None:
    reg = rows(facts(destination_country="CN", product_flags=["food"], on_date=on))
    assert [h.rule_key for h in reg["REG_GACC_FOOD"].reasons] == [key]


def test_ac4_non_food_to_cn_has_no_gacc_registration() -> None:
    assert "REG_GACC_FOOD" not in rows(facts(destination_country="CN"))


def test_ac4_gacc_rules_cite_the_official_decrees() -> None:
    assert "gov.cn" in (rule("cn.dest.gacc_248").source_citation or "")
    assert "Decree No. 280" in (rule("cn.dest.gacc_280").source_citation or "")
    assert rule("cn.dest.gacc_248").effective_to == date(2026, 5, 31)
    assert rule("cn.dest.gacc_280").effective_from == date(2026, 6, 1)


# ---------------------------------------------------------------- AC5: SA, IN, NG, KE, CA, BR


def test_ac5_sa_saber_shipment_certificate() -> None:
    saber = rows(facts(destination_country="SA"))["REF_SABER_SHIPMENT_CERTIFICATE"]
    assert saber.requirement_kind is RequirementKind.REFERENCE
    assert saber.fact_status is FactStatus.TO_VERIFY
    assert "REF_SABER_SHIPMENT_CERTIFICATE" not in rows(facts(destination_country="AE"))


def test_ac5_in_bis_fmcs_on_every_import_as_conditional() -> None:
    reg = rows(import_into("IN"))["REG_IN_BIS_FMCS"]
    assert reg.level.value == "conditional"
    assert reg.provider is Provider.SUPPLIER  # the foreign maker/seller, on an import


def test_ac5_in_food_import_lists_fssai() -> None:
    found = rows(import_into("IN", product_flags=["food"]))
    assert {"REG_IN_FSSAI_IMPORT", "REG_IN_FSSAI_REFOM", "REF_FSSAI_NOC"} <= set(found)
    assert found["REG_IN_FSSAI_IMPORT"].provider is Provider.US  # the importer
    assert not {"REG_IN_FSSAI_IMPORT", "REF_FSSAI_NOC"} & set(rows(import_into("IN")))


def test_ac5_in_plant_import_lists_the_quarantine_permit() -> None:
    assert "REF_PQ_IMPORT_PERMIT" in rows(import_into("IN", product_flags=["plant_origin"]))
    assert "REF_PQ_IMPORT_PERMIT" not in rows(import_into("IN"))


def test_ac5_in_rules_never_fire_on_exports_from_india() -> None:
    assert not {k for k in fired(facts(destination_country="DE")) if k.startswith("in.dest.")}


def test_ac5_ng_form_m_blocks_and_paar() -> None:
    found = rows(facts(destination_country="NG"))
    form_m = found["REF_FORM_M"]
    assert form_m.blocks_stage is RequirementStage.DOCS
    assert form_m.provider is Provider.BUYER
    assert found["REF_PAAR"].needed_by_stage is RequirementStage.ARRIVED
    assert "ng.dest.coo" in {h.rule_key for h in found["COO"].reasons}
    assert "cbn.gov.ng" in (rule("ng.dest.form_m").source_citation or "")


def test_ac5_ke_import_declaration_form() -> None:
    idf = rows(facts(destination_country="KE"))["REF_IDF"]
    assert idf.requirement_kind is RequirementKind.REFERENCE
    assert idf.blocks_stage is None


def test_ac5_ca_emanifest_by_carrier_and_importer_bn_rm() -> None:
    found = rows(facts(destination_country="CA"))
    assert found["REF_ACI_EMANIFEST"].provider is Provider.CARRIER
    bn = found["REG_CA_BN_RM"]
    assert (bn.requirement_kind, bn.provider) == (RequirementKind.REGISTRATION, Provider.BUYER)


def test_ac5_br_operador_estrangeiro_and_lpco() -> None:
    found = rows(facts(destination_country="BR"))
    assert found["REG_BR_OPERADOR_ESTRANGEIRO"].provider is Provider.US
    assert found["REF_LPCO"].level.value == "conditional"


@pytest.mark.parametrize(
    ("country", "prefix"),
    [
        ("SA", "gcc.dest."),
        ("EG", "eg.dest."),
        ("NG", "ng.dest."),
        ("KE", "ke.dest."),
        ("CA", "ca.dest."),
        ("BR", "br.dest."),
        ("AE", "gcc.dest."),
    ],
)
def test_ac5_each_destination_has_a_rule(country: str, prefix: str) -> None:
    assert any(k.startswith(prefix) for k in fired(facts(destination_country=country)))


# ---------------------------------------------------------------- AC6: provenance


def test_ac6_every_new_rule_is_to_verify_with_a_note_and_a_citation() -> None:
    found = dest_rules()
    assert len(found) >= 21
    for _, r in found:
        assert r.side is RuleSide.DESTINATION, r.rule_key
        # Only a qualified person marks a regulatory fact verified (ADR 0250 §9).
        assert r.status is FactStatus.TO_VERIFY, r.rule_key
        assert r.verify, r.rule_key
        assert "https://" in (r.source_citation or ""), r.rule_key


def test_ac6_cited_sources_that_were_read_carry_a_read_date() -> None:
    for _, r in dest_rules():
        cite = r.source_citation or ""
        if "to verify" not in cite:
            assert re.search(r"read \d{4}-\d{2}-\d{2}", cite), r.rule_key


def test_ac6_every_new_rule_has_a_register_entry() -> None:
    register = vr.load_register()
    ours = [i for i in register.items if i.id in REGISTER_IDS]
    assert {i.id for i in ours} == REGISTER_IDS
    packs_dir = "app/rules/starter/packs/"
    for code, r in dest_rules():
        path = f"{packs_dir}{'gcc' if code == 'GCC' else code.lower()}.yaml"
        assert any(a.path == path for i in ours for a in i.anchors), r.rule_key
    _, result, _ = vr.build(vr.ROOT)
    assert not result.stale, vr.explain(result)
    assert not [o for o in result.unregistered if o.path.startswith(packs_dir)]


def test_ac6_existing_gcc_rules_are_unchanged() -> None:
    gcc = next(p for p in starter_packs() if p.code == "GCC")
    keys = {r.rule_key: r for r in gcc.rules}
    expected = {
        "gcc.coo": "COO",
        "gcc.ci.attested": "CI",
        "gcc.spices.phyto": "PHYTO",
        "gcc.spices.coa": "COA",
        "gcc.food.health": "HEALTH",
        "gcc.halal": "HALAL",
    }
    for key, code in expected.items():
        assert keys[key].document_type_code == code
        assert keys[key].status is FactStatus.TO_VERIFY
    assert keys["gcc.ci.attested"].provider is RuleProvider.SELLER
    assert keys["gcc.coo"].needed_by_stage is RequirementStage.DOCS


def test_ac6_new_packs_name_the_right_jurisdiction() -> None:
    by_code = {p.code: p for p in starter_packs()}
    for code in ("EG", "CN", "IN", "AU", "NG", "KE", "CA", "BR"):
        assert by_code[code].jurisdiction == code
