"""Export-control regimes as pack facts (ADR 0284): the fact refuses bad values when built, the pack
walks, narrows and looks it up, the contents check catches what construction can't, and
`GET /country-packs/{code}` shows it with the standard fact fields. No pack states a regime yet
(E07 adds them), so every real pack keeps passing."""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.base import CountryPack
from app.packs.facts import (
    Destination,
    ExportControlRegime,
    FactStatus,
    TaxEffect,
    TaxTreatment,
    TreatmentKind,
    to_verify,
    verified,
)
from app.packs.registry import get_pack, list_packs
from app.schemas.auth import CurrentUser
from app.services import country_pack_service
from app.services.country_pack_service import CountryPackService
from app.services.pack_facts import export_control_regime, pack_facts
from tests.packs.pack_contents import export_control_problems, problems

ECFR_774 = "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-774"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
TODAY = NOW.date()
PACKS = "/api/v1/country-packs"


def ear(**overrides: Any) -> ExportControlRegime:
    """The ticket's example regime (§7), with any field replaced."""
    values: dict[str, Any] = {
        "code": "EAR",
        "name": "Export Administration Regulations",
        "authority": "BIS",
        "list_name": "Commerce Control List",
        "list_version": "15 CFR 774 Supp. 1 (2026)",
        "code_pattern": re.compile(r"^[0-9][A-E][0-9]{3}"),
        "not_listed_code": "EAR99",
        "legend_treatment": "DCS",
        "provenance": verified(ECFR_774),
    }
    values.update(overrides)
    return ExportControlRegime(**values)


def dcs(**overrides: Any) -> TaxTreatment:
    values: dict[str, Any] = {
        "code": "DCS",
        "name": "Destination Control Statement",
        "kind": TreatmentKind.EXPORT_CONTROL,
        "applies_when": "Items on the Commerce Control List are exported",
        "legal_basis": "15 CFR 758.6(a)(1)",
        "destinations": (Destination.ABROAD,),
        "legend": "These items are controlled by the U.S. Government.",
        "legend_required": True,
        "provenance": verified("https://www.ecfr.gov/current/title-15/part-758/section-758.6"),
    }
    values.update(overrides)
    return TaxTreatment(**values)


def with_regimes(pack: CountryPack, *regimes: ExportControlRegime, **extra: Any) -> CountryPack:
    return dataclasses.replace(pack, export_control_regimes=regimes, **extra)


def synthetic() -> CountryPack:
    """`_global` with the DCS treatment and the example regime."""
    return with_regimes(get_pack("_global"), ear(), tax_treatments=(dcs(),))


# ---------------------------------------------------------------------------------------------
# AC1: the fact validates on build and carries provenance


def test_example_regime_builds_with_its_provenance() -> None:
    regime = ear()
    assert regime.status is FactStatus.VERIFIED
    assert regime.provenance.sources == (ECFR_774,)
    assert regime.in_force(TODAY)
    assert (regime.general_licences, regime.notes, regime.member_state) == ((), (), None)


def test_a_regime_to_verify_says_what() -> None:
    regime = ear(provenance=to_verify("BIS guidance", what="Read the current CCL supplement"))
    assert regime.status is FactStatus.TO_VERIFY
    assert regime.provenance.verify == "Read the current CCL supplement"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": ""}, "a regime name is non-empty"),
        ({"name": " Export Administration Regulations"}, "a regime name is non-empty"),
        ({"authority": ""}, "an authority is non-empty"),
        ({"list_name": ""}, "a list name is non-empty"),
        ({"list_version": ""}, "a list version is non-empty"),
        ({"list_version": "v" * 121}, "a list version is at most 120"),
        ({"code": "ear"}, "a regime code is UPPER_SNAKE"),
        ({"code": "EAR-1"}, "a regime code is UPPER_SNAKE"),
        ({"code": "E" * 25}, "a regime code is at most 24"),
        ({"code_pattern": r"^[0-9][A-E][0-9]{3}"}, "a code pattern is a compiled str pattern"),
        ({"code_pattern": re.compile(rb"^[0-9]")}, "a code pattern is a compiled str pattern"),
        ({"code_pattern": re.compile("")}, "doesn't accept an empty code"),
        ({"code_pattern": re.compile(r"[0-9]*")}, "doesn't accept an empty code"),
        ({"code_pattern": re.compile(r"^[A-Z]{3}[0-9]{2}$")}, "can't look like a listed one"),
        ({"not_listed_code": ""}, "a not-listed code is non-empty"),
        ({"not_listed_code": "N" * 33}, "a not-listed code is at most 32"),
        ({"general_licences": ("OGEL", "OGEL")}, "general licences are listed once"),
        ({"general_licences": ("",)}, "a general licence is non-empty"),
        ({"legend_treatment": "dcs"}, "a legend treatment code is UPPER_SNAKE"),
        (
            {"effective_from": date(2026, 2, 1), "effective_to": date(2026, 1, 1)},
            "can't stop applying before it starts",
        ),
        ({"member_state": "Germany"}, "member_state is an ISO alpha-2 code"),
    ],
)
def test_bad_regimes_are_refused_when_built(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ear(**changes)


def test_a_regime_without_a_not_listed_code_builds() -> None:
    eu = ear(
        code="EU_DUAL_USE",
        name="EU dual-use export controls",
        authority="National competent authority",
        list_name="Annex I of Regulation (EU) 2021/821",
        list_version="Delegated Regulation (EU) 2025/2003",
        code_pattern=re.compile(r"^[0-9][A-E][0-9]{3}[a-z0-9.]*$"),
        not_listed_code=None,
        legend_treatment=None,
    )
    assert eu.not_listed_code is None
    assert eu.accepts("5A002a.1")
    assert not eu.accepts("EAR99")


def test_codes_are_matched_from_the_start_and_capped_at_the_column_width() -> None:
    regime = ear()
    assert regime.is_listed_code("5A002")
    assert regime.is_listed_code("5A002a1")  # the example pattern doesn't anchor the end
    assert not regime.is_listed_code("X5A002")
    assert not regime.is_listed_code("5A002" + "a" * 28)  # longer than varchar(32)
    assert not regime.is_listed_code("EAR99")
    assert regime.accepts("EAR99")
    assert not regime.accepts("ear99")
    anchored = ear(code_pattern=re.compile(r"^[0-9][A-E][0-9]{3}$"))
    assert not anchored.is_listed_code("5A002a1")


# ---------------------------------------------------------------------------------------------
# The pack: field, keyed facts, narrowing, lookup


def test_regimes_are_keyed_facts_after_every_other_one() -> None:
    base = synthetic()
    before = list(dataclasses.replace(base, export_control_regimes=()).keyed_facts())
    later = ear(effective_from=date(2027, 1, 1), list_version="15 CFR 774 Supp. 1 (2027)")
    stated = with_regimes(base, ear(effective_to=date(2026, 12, 31)), later)
    after = list(stated.keyed_facts())
    assert after[: len(before)] == before
    assert [k for k, _ in after[len(before) :]] == [
        "export_control_regime:EAR:..2026-12-31",
        "export_control_regime:EAR:2027-01-01..",
    ]
    assert list(stated.facts())[-2:] == list(stated.export_control_regimes)


def test_lookup_by_code_and_date() -> None:
    old = ear(effective_to=date(2026, 12, 31))
    new = ear(effective_from=date(2027, 1, 1), list_version="15 CFR 774 Supp. 1 (2027)")
    pack = with_regimes(get_pack("_global"), old, new)
    assert pack.export_control_regime(" ear ") is old
    assert pack.export_control_regime("EAR", date(2026, 6, 1)) is old
    assert pack.export_control_regime("EAR", date(2027, 6, 1)) is new
    assert pack.export_control_regime("SCOMET") is None
    assert get_pack("_global").export_control_regime("EAR", TODAY) is None
    assert get_pack("US").export_control_regime("EAR", TODAY) is not None


def test_member_state_narrowing_keeps_union_and_own_regimes() -> None:
    union = ear(code="EU_DUAL_USE", legend_treatment=None, not_listed_code=None)
    de = ear(code="DE_NATIONAL", legend_treatment=None, member_state="DE", not_listed_code=None)
    fr = ear(code="FR_NATIONAL", legend_treatment=None, member_state="FR", not_listed_code=None)
    pack = with_regimes(get_pack("EU"), union, de, fr)
    narrowed = pack.narrowed_to("DE")
    assert narrowed.export_control_regimes == (union, de)
    keys = [k for k, _ in narrowed.keyed_facts() if k.startswith("export_control_regime:")]
    assert keys == ["export_control_regime:EU_DUAL_USE", "export_control_regime:DE_NATIONAL:DE"]


# ---------------------------------------------------------------------------------------------
# AC1: the contents check


def test_check_accepts_the_example_regime_with_its_legend() -> None:
    assert problems(synthetic()) == []


def test_check_accepts_a_regime_printing_the_us_dcs() -> None:
    us = get_pack("US")
    pack = with_regimes(us, ear(legend_treatment="DESTINATION_CONTROL_STATEMENT"))
    assert problems(pack) == []


def test_check_flags_duplicate_codes_but_accepts_adjacent_windows() -> None:
    pack = with_regimes(synthetic(), ear(), ear(name="EAR, again"))
    assert export_control_problems(pack) == ["_global export_control_regime EAR: listed twice"]
    assert "_global export_control_regime EAR: listed twice" in problems(pack)
    adjacent = with_regimes(
        synthetic(),
        ear(effective_to=date(2026, 12, 31)),
        ear(effective_from=date(2027, 1, 1)),
    )
    assert problems(adjacent) == []


def test_check_allows_one_code_per_member_state() -> None:
    eu = get_pack("EU")
    union = ear(code="EU_DUAL_USE", legend_treatment=None)
    pack = with_regimes(eu, union, dataclasses.replace(union, member_state="DE"))
    assert export_control_problems(pack) == []


def test_check_flags_an_unknown_legend_treatment() -> None:
    pack = with_regimes(get_pack("_global"), ear())
    assert export_control_problems(pack) == [
        "_global export_control_regime EAR: unknown legend treatment DCS"
    ]


def test_check_flags_a_legend_treatment_that_is_a_tax_treatment() -> None:
    tax = dcs(kind=TreatmentKind.TAX, effect=TaxEffect.ZERO_RATED)
    pack = with_regimes(get_pack("_global"), ear(), tax_treatments=(tax,))
    assert export_control_problems(pack) == [
        "_global export_control_regime EAR: legend treatment DCS is not an export-control treatment"
    ]


def test_check_ignores_another_member_states_legend_treatment() -> None:
    eu = get_pack("EU")
    legend = dcs(member_state="FR")
    pack = with_regimes(eu, ear(member_state="DE"), tax_treatments=(*eu.tax_treatments, legend))
    assert export_control_problems(pack) == [
        "EU export_control_regime EAR: unknown legend treatment DCS"
    ]


def test_check_finds_rules_bypassed_after_construction() -> None:
    broken = ear(general_licences=("OGEL",))
    object.__setattr__(broken, "code", "ear")
    object.__setattr__(broken, "code_pattern", "[")
    object.__setattr__(broken, "general_licences", ("OGEL", "OGEL"))
    object.__setattr__(broken, "list_version", "v" * 121)
    object.__setattr__(broken, "name", "The agent's list ")
    found = export_control_problems(with_regimes(synthetic(), broken))
    label = "_global export_control_regime ear"
    assert found == [
        f"{label}: code is not UPPER_SNAKE",
        f"{label}: code pattern doesn't compile",
        f"{label}: list version longer than 120",
        f"{label}: a general licence is listed twice",
        f"{label}: copy is empty, untrimmed or says 'agent' or 'TODO'",
    ]


def test_check_finds_a_pattern_that_accepts_empty_or_not_listed_codes() -> None:
    empty = ear()
    object.__setattr__(empty, "code_pattern", re.compile(r"[0-9]*"))
    takes_ear99 = ear(code="EAR_B")
    object.__setattr__(takes_ear99, "code_pattern", re.compile(r"^EAR"))
    found = export_control_problems(with_regimes(synthetic(), empty, takes_ear99))
    assert found == [
        "_global export_control_regime EAR: code pattern accepts an empty code",
        "_global export_control_regime EAR_B: code pattern accepts the not-listed code",
    ]


def test_check_finds_a_verified_regime_without_a_url() -> None:
    provenance = verified(ECFR_774)
    object.__setattr__(provenance, "sources", ("15 CFR 774",))
    found = problems(with_regimes(synthetic(), ear(provenance=provenance)))
    assert any(p.endswith("verified without a primary-source URL") for p in found), found


# ---------------------------------------------------------------------------------------------
# AC2: every existing pack still passes, with no regime data


@pytest.mark.parametrize("pack", list_packs(), ids=lambda p: p.code)
def test_no_real_pack_states_a_regime_and_all_pass(pack: CountryPack) -> None:
    if pack.code != "US":  # #497: the US pack declares the EAR
        assert pack.export_control_regimes == ()
    assert export_control_problems(pack) == []
    assert problems(pack) == []


# ---------------------------------------------------------------------------------------------
# AC3: the API mapping and GET /country-packs/{code}


def test_mapping_carries_the_standard_fact_fields() -> None:
    later = ear(
        effective_from=date(2027, 1, 1),
        general_licences=("STA",),
        notes=("License Exception STA needs a prior consignee statement.",),
    )
    read = export_control_regime(later, TODAY).model_dump(mode="json")
    assert read == {
        "status": "verified",
        "sources": [ECFR_774],
        "verify": None,
        "effective_from": "2027-01-01",
        "effective_to": None,
        "current": False,
        "member_state": None,
        "code": "EAR",
        "name": "Export Administration Regulations",
        "authority": "BIS",
        "list_name": "Commerce Control List",
        "list_version": "15 CFR 774 Supp. 1 (2026)",
        "code_pattern": "^[0-9][A-E][0-9]{3}",
        "not_listed_code": "EAR99",
        "general_licences": ["STA"],
        "legend_treatment": "DCS",
        "notes": ["License Exception STA needs a prior consignee statement."],
    }
    facts = pack_facts(synthetic(), TODAY)
    assert [r.code for r in facts.export_control_regimes] == ["EAR"]
    assert facts.export_control_regimes[0].current is True
    assert pack_facts(get_pack("_global"), TODAY).export_control_regimes == []


class Enabled:
    async def codes(self) -> list[str]:
        return ["DE"]


class Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="IN", timezone="Asia/Kolkata")


@pytest.fixture
def api(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        Enabled(),  # type: ignore[arg-type]
        Tenants(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=ctx.tenant_id,
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )
    with clock.frozen_at(NOW):
        yield


async def detail(client: httpx.AsyncClient, code: str) -> dict[str, Any]:
    r = await client.get(f"{PACKS}/{code}")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


@pytest.mark.usefixtures("api")
async def test_us_detail_lists_the_ear_regime(client: httpx.AsyncClient) -> None:
    us = await detail(client, "US")
    ear_regimes = [r for r in us["export_control_regimes"] if r["code"] == "EAR"]
    assert len(ear_regimes) == 1
    assert ear_regimes[0]["not_listed_code"] == "EAR99"
    assert ear_regimes[0]["status"] == "to_verify"
    assert (await detail(client, "_global"))["export_control_regimes"] == []


@pytest.mark.usefixtures("api")
async def test_us_detail_shows_a_declared_regime_with_its_fact_fields(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    us = get_pack("US")
    declared = with_regimes(
        us,
        ear(
            legend_treatment="DESTINATION_CONTROL_STATEMENT",
            provenance=to_verify(ECFR_774, what="Check the CCL supplement's date"),
        ),
    )
    real = country_pack_service.get_pack
    monkeypatch.setattr(
        country_pack_service,
        "get_pack",
        lambda code: declared if code.strip().upper() == "US" else real(code),
    )
    body = await detail(client, "US")
    [regime] = body["export_control_regimes"]
    assert {k: regime[k] for k in ("status", "sources", "verify", "current", "member_state")} == {
        "status": "to_verify",
        "sources": [ECFR_774],
        "verify": "Check the CCL supplement's date",
        "current": True,
        "member_state": None,
    }
    assert (regime["code"], regime["not_listed_code"], regime["legend_treatment"]) == (
        "EAR",
        "EAR99",
        "DESTINATION_CONTROL_STATEMENT",
    )
    # The regime counts in the pack's verification totals like every other fact.
    assert body["facts_to_verify"] >= 1
