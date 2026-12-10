"""Destination requirements in the EU, GB and US starter packs (#132, BM-117, GLOBAL_PLAN §5.7).

Synthetic shipments go through `required_documents` with the starter packs. Every assertion is
about the rules #132 adds being present (`>=`, `in`): later tickets add more rules to these packs.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest

from app.core.rules_constants import FactStatus, Provider, RequirementKind, RequirementLevel
from app.rules.requirements import RequiredDocument, ShipmentFacts, required_documents
from app.rules.starter import starter_packs, starter_snapshots

PACKS = starter_snapshots()
CBAM_DOC = "CBAM_EMISSIONS"
CBAM_REG = "REG_CBAM_AUTHORISED_DECLARANT"
EUDR = "REF_EUDR_DDS_REFERENCE"
ISF_REF = "REF_ISF_TRANSACTION_NUMBER"
FDA_PN = "REF_FDA_PN_CONFIRMATION_NUMBER"
FDA_REG = "REG_FDA_FOOD_FACILITY"
NEW_KEYS = {
    "eu.dest.cbam.emissions",
    "eu.dest.cbam.declarant",
    "eu.dest.eudr.dds",
    "eu.dest.reach.only_representative",
    "eu.dest.gpsr.responsible_person",
    "gb.dest.ens",
    "us.dest.isf.reference",
    "us.dest.fda.prior_notice",
    "us.dest.fda.facility_registration",
    "us.dest.uflpa",
}
# The rules the EU and US starter packs had before #132 (AC6): still there, still documents.
EXISTING = {
    "EU": {
        "eu.ens": "ENS",
        "eu.sds.reach": "SDS",
        "eu.reach.confirmation": "REACH_CONF",
        "eu.api.written_confirmation": "API_WC",
        "eu.api.coa": "COA",
        "eu.api.gmp": "GMP_CERT",
        "eu.organic.coi": "ORGANIC_COI",
        "eu.phyto": "PHYTO",
    },
    "US": {
        "us.isf": "ISF",
        "us.ci.content": "CI",
        "us.steel.mill_cert": "MILL_CERT",
        "us.engineering.coo": "COO",
        "us.ispm15": "FUMIG",
    },
}


def facts(**overrides: Any) -> ShipmentFacts:
    base: dict[str, Any] = {
        "origin_country": "IN",
        "destination_country": "DE",
        "transport_mode": "sea",
        "incoterm": "CIF",
        "payment_method": "advance",
        "on_date": date(2026, 12, 31),
    }
    base.update(overrides)
    return ShipmentFacts.model_validate(base)


def rows(f: ShipmentFacts) -> dict[str, RequiredDocument]:
    return {d.document_type_code: d for d in required_documents(f, PACKS)}


def keys(doc: RequiredDocument) -> list[str]:
    return [h.rule_key for h in doc.reasons]


# ---------------------------------------------------------------- AC1: CBAM


def test_ac1_steel_to_germany_lists_the_cbam_requirements() -> None:
    found = rows(facts(hs_codes=["7208.51"]))
    assert {CBAM_DOC, CBAM_REG} <= found.keys()
    emissions = found[CBAM_DOC]
    assert emissions.requirement_kind is RequirementKind.DOCUMENT
    assert emissions.provider is Provider.SUPPLIER
    assert keys(emissions) == ["eu.dest.cbam.emissions"]
    assert "HS 720851 is within 7205-7229" in emissions.reasons[0].matched
    declarant = found[CBAM_REG]
    assert declarant.requirement_kind is RequirementKind.REGISTRATION
    assert declarant.registration_type == "CBAM_AUTHORISED_DECLARANT"
    assert declarant.provider is Provider.BUYER  # the EU importer
    # The 50-tonne yearly threshold per importer can't be read from one shipment.
    assert declarant.level is RequirementLevel.CONDITIONAL
    assert any("50 tonnes" in note for note in declarant.notes)
    assert declarant.fact_status is FactStatus.TO_VERIFY
    assert declarant.fact_verify


@pytest.mark.parametrize(
    "hs", ["7601.10", "2523.29", "3102.10", "7318.15", "2804.10", "7202.11", "7326.90"]
)
def test_ac1_other_annex_i_goods_list_cbam(hs: str) -> None:
    assert {CBAM_DOC, CBAM_REG} <= rows(facts(hs_codes=[hs])).keys()


@pytest.mark.parametrize(
    "hs",
    [
        "7204.10",  # ferrous scrap: excluded from Annex I
        "7202.21",  # ferro-silicon: excluded
        "7202.99",  # other ferro-alloys: excluded
        "7602.00",  # aluminium scrap: not listed
        "3105.60",  # P+K fertilisers: excluded
        "7315.11",  # chain: not listed
        "0901.11",
    ],
)
def test_ac1_goods_outside_annex_i_list_no_cbam(hs: str) -> None:
    assert not {CBAM_DOC, CBAM_REG} & rows(facts(hs_codes=[hs])).keys()


def test_ac1_cbam_is_destination_side_and_from_2026() -> None:
    to_us = rows(facts(destination_country="US", hs_codes=["7208.51"]))
    assert not {CBAM_DOC, CBAM_REG} & to_us.keys()
    assert CBAM_DOC not in rows(facts(hs_codes=["7208.51"], on_date=date(2025, 12, 31)))
    assert CBAM_DOC in rows(facts(hs_codes=["7208.51"], on_date=date(2026, 1, 1)))


# ---------------------------------------------------------------- AC2: EUDR


@pytest.mark.parametrize(
    ("on", "listed"),
    [
        (date(2026, 12, 29), False),
        (date(2026, 12, 30), True),
        (date(2027, 1, 15), True),
    ],
)
def test_ac2_coffee_to_germany_lists_the_dds_reference_from_30_december_2026(
    on: date, listed: bool
) -> None:
    found = rows(facts(hs_codes=["0901.11"], on_date=on))
    assert (EUDR in found) is listed
    if listed:
        dds = found[EUDR]
        assert dds.requirement_kind is RequirementKind.REFERENCE
        assert dds.reference_label == "EUDR DDS reference"
        assert keys(dds) == ["eu.dest.eudr.dds"]
        assert any("30 June 2027" in note for note in dds.notes)  # micro and small operators


@pytest.mark.parametrize("hs", ["1801.00", "4011.10", "4407.11", "1201.90", "1511.10", "9403.60"])
def test_ac2_other_annex_i_commodities_list_the_dds_reference(hs: str) -> None:
    assert EUDR in rows(facts(hs_codes=[hs]))


def test_ac2_no_dds_reference_for_other_goods_or_destinations() -> None:
    assert EUDR not in rows(facts(hs_codes=["0904.11"]))  # pepper: not a relevant product
    assert EUDR not in rows(facts(hs_codes=["4901.99"]))  # printed books: deleted by 2025/2650
    assert EUDR not in rows(facts(destination_country="US", hs_codes=["0901.11"]))


# ---------------------------------------------------------------- AC3: US


def us_import(**overrides: Any) -> ShipmentFacts:
    return facts(
        trade_direction="import",
        origin_country="CN",
        destination_country="US",
        **overrides,
    )


def test_ac3_food_from_china_by_sea_lists_isf_prior_notice_and_registration() -> None:
    found = rows(us_import(hs_codes=["2008.19"], product_flags=["food"]))
    assert {ISF_REF, FDA_PN, FDA_REG, "ISF"} <= found.keys()
    isf = found[ISF_REF]
    assert isf.requirement_kind is RequirementKind.REFERENCE
    assert isf.reference_label == "ISF transaction number"
    assert isf.provider is Provider.US  # the importer: us, in an import
    pn = found[FDA_PN]
    assert pn.requirement_kind is RequirementKind.REFERENCE
    assert any("8 hours by water" in note for note in pn.notes)
    reg = found[FDA_REG]
    assert reg.requirement_kind is RequirementKind.REGISTRATION
    assert reg.registration_type == "FDA_FOOD_FACILITY"
    assert reg.provider is Provider.SUPPLIER


def test_ac3_non_food_has_no_fda_rows_and_air_has_no_isf_reference() -> None:
    sea = rows(us_import(hs_codes=["8481.80"]))
    assert ISF_REF in sea
    assert not {FDA_PN, FDA_REG} & sea.keys()
    air = rows(us_import(transport_mode="air", product_flags=["food"]))
    assert ISF_REF not in air
    assert {FDA_PN, FDA_REG} <= air.keys()


def test_ac3_uflpa_evidence_is_conditional_for_us_imports() -> None:
    uflpa = rows(us_import(hs_codes=["6109.10"]))["UFLPA_TRACE"]
    assert uflpa.level is RequirementLevel.CONDITIONAL
    assert keys(uflpa) == ["us.dest.uflpa"]
    assert "UFLPA_TRACE" not in rows(facts(hs_codes=["6109.10"]))  # to DE


# ---------------------------------------------------------------- AC4: GB


def test_ac4_eu_to_gb_lists_the_s_and_s_gb_ens() -> None:
    found = rows(facts(origin_country="FR", destination_country="GB", transport_mode="road"))
    ens = found["ENS"]
    assert "gb.dest.ens" in keys(ens)
    assert ens.provider is Provider.CARRIER
    assert "destination is GB" in ens.reasons[0].matched
    assert any("31 January 2025" in note for note in ens.notes)


def test_ac4_gb_pack_resolves_and_speaks_only_for_gb() -> None:
    gb = next(p for p in starter_packs() if p.code == "GB")
    assert gb.jurisdiction == "GB"
    from_gb = rows(facts(origin_country="GB", destination_country="DE", transport_mode="road"))
    assert all("gb.dest.ens" not in keys(d) for d in from_gb.values())


# ---------------------------------------------------------------- EU: REACH, GPSR


def test_reach_only_representative_and_gpsr_responsible_person() -> None:
    chem = rows(facts(product_categories=["chemicals"]))["REG_REACH_ONLY_REPRESENTATIVE"]
    assert chem.requirement_kind is RequirementKind.REGISTRATION
    assert chem.level is RequirementLevel.CONDITIONAL
    gpsr = rows(facts(product_categories=["textiles"]))["REG_GPSR_RESPONSIBLE_PERSON"]
    assert gpsr.provider is Provider.BUYER
    assert "REG_GPSR_RESPONSIBLE_PERSON" not in rows(facts(product_categories=["chemicals"]))


# ---------------------------------------------------------------- AC5: sources


def new_rules() -> list[Any]:
    return [r for p in starter_packs() for r in p.rules if r.rule_key in NEW_KEYS]


def test_ac5_every_new_rule_cites_an_official_source_and_is_to_verify() -> None:
    rules = new_rules()
    assert {r.rule_key for r in rules} == NEW_KEYS  # ids are #132's own, all loaded
    official = ("eur-lex.europa.eu", "www.gov.uk", "www.govinfo.gov")
    for rule in rules:
        citation = rule.source_citation or ""
        assert "https://" in citation, rule.rule_key
        assert any(host in citation for host in official), rule.rule_key
        assert re.search(r"read \d{4}-\d{2}-\d{2}", citation), rule.rule_key
        if rule.status is FactStatus.TO_VERIFY:
            assert rule.verify, rule.rule_key


def test_ac5_new_rule_keys_use_the_reserved_prefixes() -> None:
    for pack in starter_packs():
        for rule in pack.rules:
            if rule.rule_key in NEW_KEYS:
                assert rule.rule_key.startswith(f"{pack.code.lower()}.dest."), rule.rule_key


# ---------------------------------------------------------------- AC6: existing rules


@pytest.mark.parametrize("code", sorted(EXISTING))
def test_ac6_existing_rules_are_unchanged(code: str) -> None:
    pack = next(p for p in starter_packs() if p.code == code)
    by_key = {r.rule_key: r for r in pack.rules}
    for key, doc in EXISTING[code].items():
        rule = by_key[key]
        assert rule.requirement_kind is RequirementKind.DOCUMENT
        assert rule.document_type_code == doc
        assert rule.effective_from is None


def test_ac6_existing_eu_sea_ens_still_lists_for_eu_destinations() -> None:
    ens = rows(facts())["ENS"]
    assert keys(ens) == ["eu.ens"]
