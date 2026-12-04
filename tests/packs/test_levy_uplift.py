"""A levy's base can include a percentage uplift of the customs value, with exempt origins (#444).

South African import VAT is charged on the added tax value: customs value + 10 % + non-rebated
duties (VAT Act s.13(2)(a); SARS CE-G06 §5.1). Goods originating in and imported from Botswana,
Lesotho, Namibia or Eswatini get no uplift (s.13(2)(b)). Synthetic values throughout."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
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
from app.packs.facts import (
    CUSTOMS_VALUE,
    CustomsValueRule,
    ImportLevy,
    ValueBasis,
    levy_base,
    verified,
)
from app.packs.registry import list_packs
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from app.services.pack_facts import customs_value as customs_value_read

SOURCE = verified("https://example.gov/vat-act")
BLNS = ("BW", "LS", "NA", "SZ")
PACKS = "/api/v1/country-packs"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


def duty(**kw: Any) -> ImportLevy:
    return ImportLevy(
        code="CUSTOMS_DUTY", name="Customs duty", base=(CUSTOMS_VALUE,), provenance=SOURCE, **kw
    )


def vat(**kw: Any) -> ImportLevy:
    fields: dict[str, Any] = {
        "code": "VAT",
        "name": "Import VAT",
        "base": (CUSTOMS_VALUE, "CUSTOMS_DUTY"),
        "rate": Decimal(15),
        "base_uplift": Decimal(10),
        "uplift_exempt_origins": BLNS,
        "provenance": SOURCE,
    }
    fields.update(kw)
    return ImportLevy(**fields)


# ---------------------------------------------------------------------------------------------
# AC1: the fields build, and inconsistent values are refused


def test_ac1_uplifted_levy_builds() -> None:
    levy = vat()
    assert (levy.base_uplift, levy.uplift_exempt_origins, levy.uplift_exempt_when) == (
        Decimal(10),
        BLNS,
        "origin_and_export",
    )
    assert vat(uplift_exempt_when="origin").uplift_exempt_when == "origin"
    assert vat(base_uplift=Decimal(100)).base_uplift == Decimal(100)
    assert vat(base_uplift=Decimal("0.01"), uplift_exempt_origins=()).uplift_exempt_origins == ()
    plain = duty()
    assert (plain.base_uplift, plain.uplift_exempt_origins, plain.uplift_exempt_when) == (
        None,
        (),
        "origin_and_export",
    )
    rule = CustomsValueRule(
        basis=ValueBasis.CIF,
        description="CIF value",
        legal_basis="Customs Act s.65",
        levies=(duty(), vat()),
        provenance=SOURCE,
    )
    assert [lv.code for lv in rule.levies] == ["CUSTOMS_DUTY", "VAT"]


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: vat(base=("CUSTOMS_DUTY",)), "needs VALUE in the base"),
        (lambda: vat(base_uplift=Decimal(0)), "above 0 and at most 100"),
        (lambda: vat(base_uplift=Decimal(-5)), "above 0 and at most 100"),
        (lambda: vat(base_uplift=Decimal("100.01")), "above 0 and at most 100"),
        (lambda: vat(base_uplift=None), "exempt origins need a base uplift"),
        (lambda: duty(uplift_exempt_origins=("BW",)), "exempt origins need a base uplift"),
        (lambda: vat(uplift_exempt_origins=("bw", "LS")), "ISO alpha-2"),
        (lambda: vat(uplift_exempt_origins=("BWA",)), "ISO alpha-2"),
        (lambda: vat(uplift_exempt_origins=("BW", "LS", "BW")), "listed once"),
        (lambda: vat(uplift_exempt_when="export"), "uplift_exempt_when"),
    ],
    ids=[
        "no-value-in-base",
        "zero",
        "negative",
        "over-100",
        "origins-without-uplift",
        "duty-origins-without-uplift",
        "lower-case",
        "alpha-3",
        "duplicate",
        "unknown-condition",
    ],
)
def test_ac1_validation(build: Callable[[], ImportLevy], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()


# ---------------------------------------------------------------------------------------------
# AC2-AC3: levy_base


def test_ac2_sars_example() -> None:
    """SARS CE-G06 Example 1: customs value R1,000, uplift R100, duty R50: ATV R1,150, VAT R172.50."""
    levy = vat()
    base = levy_base(
        levy,
        customs_value=Decimal(1000),
        earlier={"CUSTOMS_DUTY": Decimal(50)},
        origin="CN",
        export_country="CN",
    )
    assert base == Decimal(1150)
    assert levy.rate is not None
    assert base * levy.rate / Decimal(100) == Decimal("172.50")


def base_for(levy: ImportLevy, origin: str | None, export_country: str | None) -> Decimal:
    return levy_base(
        levy,
        customs_value=Decimal(1000),
        earlier={"CUSTOMS_DUTY": Decimal(50)},
        origin=origin,
        export_country=export_country,
    )


@pytest.mark.parametrize(
    ("when", "origin", "export_country", "expected"),
    [
        ("origin_and_export", "BW", "BW", "1050"),  # originates in and imported from BLNS
        ("origin_and_export", "BW", "NA", "1050"),  # both in the list
        ("origin_and_export", "BW", "ZA", "1150"),  # imported from outside the list
        ("origin_and_export", "CN", "BW", "1150"),  # originates outside the list
        ("origin_and_export", "BW", None, "1150"),  # export country unknown: uplift applies
        ("origin_and_export", None, None, "1150"),  # origin unknown: uplift applies
        ("origin", "BW", "ZA", "1050"),  # origin alone decides
        ("origin", "BW", None, "1050"),
        ("origin", "CN", "BW", "1150"),
        ("origin", None, "BW", "1150"),
    ],
)
def test_ac3_exempt_origins(
    when: str, origin: str | None, export_country: str | None, expected: str
) -> None:
    assert base_for(vat(uplift_exempt_when=when), origin, export_country) == Decimal(expected)


def test_ac3_uplift_only_on_its_own_levy() -> None:
    # Customs duty keeps the plain customs value; the uplift is exact, with no rounding.
    assert base_for(duty(), "CN", "CN") == Decimal(1000)
    odd = levy_base(
        vat(base_uplift=Decimal("7.5")),
        customs_value=Decimal("333.33"),
        earlier={"CUSTOMS_DUTY": Decimal("0.01")},
        origin="CN",
        export_country="CN",
    )
    assert odd == Decimal("333.33") + Decimal("24.99975") + Decimal("0.01")


def test_levy_base_refuses_a_missing_earlier_amount() -> None:
    with pytest.raises(ValueError, match="needs the amount of CUSTOMS_DUTY"):
        levy_base(vat(), customs_value=Decimal(1000), earlier={}, origin="CN", export_country="CN")


# ---------------------------------------------------------------------------------------------
# AC4: every existing pack's levies keep their old base


def old_base(levy: ImportLevy, value: Decimal, earlier: dict[str, Decimal]) -> Decimal:
    return sum((value if c == CUSTOMS_VALUE else earlier[c] for c in levy.base), start=Decimal(0))


def test_ac4_existing_levies_unchanged() -> None:
    value = Decimal("12345.6789")
    checked = 0
    for pack in list_packs():
        for rule in pack.customs_value:
            earlier: dict[str, Decimal] = {}
            for i, levy in enumerate(rule.levies, start=1):
                expected = old_base(levy, value, earlier)
                if levy.base_uplift is not None:  # a pack that states an uplift (ZA VAT, #166)
                    expected += value * levy.base_uplift / Decimal(100)
                for origin in (None, "CN", "BW"):
                    got = levy_base(
                        levy,
                        customs_value=value,
                        earlier=earlier,
                        origin=origin,
                        export_country=origin,
                    )
                    if origin == "BW" and "BW" in levy.uplift_exempt_origins:
                        continue
                    assert got == expected, (pack.code, levy.code, origin)
                earlier[levy.code] = Decimal(i) * Decimal("101.01")
                checked += 1
    assert checked >= 3  # IN alone states BCD, SWS and IGST


# ---------------------------------------------------------------------------------------------
# AC5: the country-pack API shows the three fields


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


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
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    with clock.frozen_at(NOW):
        yield


@pytest.mark.usefixtures("api")
async def test_ac5_endpoint_fields(client: httpx.AsyncClient) -> None:
    seen = 0
    for pack in list_packs():
        if not any(rule.levies for rule in pack.customs_value):
            continue
        r = await client.get(f"{PACKS}/{pack.code}")
        assert r.status_code == 200, (pack.code, r.text)
        stated = {lv.code: lv for rule in pack.customs_value for lv in rule.levies}
        for rule in r.json()["customs_value"]:
            for lv in rule["levies"]:
                fact = stated[lv["code"]]
                expected_uplift = None if fact.base_uplift is None else str(fact.base_uplift)
                assert (
                    lv["base_uplift"],
                    lv["uplift_exempt_origins"],
                    lv["uplift_exempt_when"],
                ) == (
                    expected_uplift,
                    list(fact.uplift_exempt_origins),
                    fact.uplift_exempt_when,
                ), (pack.code, lv["code"])
                if fact.base_uplift is None:
                    assert (lv["base_uplift"], lv["uplift_exempt_origins"]) == (None, [])
                    assert lv["uplift_exempt_when"] == "origin_and_export"
                seen += 1
    assert seen >= 3


def test_ac5_mapper_carries_an_uplift() -> None:
    rule = CustomsValueRule(
        basis=ValueBasis.CIF,
        description="CIF value",
        legal_basis="Customs Act s.65",
        levies=(duty(), vat(uplift_exempt_when="origin")),
        provenance=SOURCE,
    )
    read = customs_value_read(rule, date(2026, 12, 4))
    shown = read.model_dump(mode="json")["levies"]
    assert [
        (lv["code"], lv["base_uplift"], lv["uplift_exempt_origins"], lv["uplift_exempt_when"])
        for lv in shown
    ] == [
        ("CUSTOMS_DUTY", None, [], "origin_and_export"),
        ("VAT", "10", list(BLNS), "origin"),
    ]


def test_ac5_replace_keeps_validation() -> None:
    # dataclasses.replace re-runs the checks, so a pack can't drop VALUE from an uplifted base.
    with pytest.raises(ValueError, match="needs VALUE in the base"):
        dataclasses.replace(vat(), base=("CUSTOMS_DUTY",))
