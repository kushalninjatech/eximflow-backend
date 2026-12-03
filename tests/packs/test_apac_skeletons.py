"""The seven APAC skeleton packs (#25): identity only, registered, cited."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.registry import get_pack
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService

# code: (currency, fiscal-year start month, research file fragment, tariff digit counts)
EXPECTED = {
    "HK": ("HKD", 4, "east-asia-oceania.md", (8,)),
    "TW": ("TWD", 1, "east-asia-oceania.md", (10, 11)),
    "SG": ("SGD", 1, "asean.md", (8,)),
    "MY": ("MYR", 1, "asean.md", (10,)),
    "PH": ("PHP", 1, "asean.md", (8,)),
    "LK": ("LKR", 4, "south-asia.md", (8,)),
    "AU": ("AUD", 7, "east-asia-oceania.md", (8, 10)),
}
NAMES = {
    "HK": "Hong Kong, China",
    "TW": "Taiwan",
    "SG": "Singapore",
    "MY": "Malaysia",
    "PH": "Philippines",
    "LK": "Sri Lanka",
    "AU": "Australia",
}


@pytest.mark.parametrize("code", EXPECTED)
def test_ac1_resolves_and_identity(code: str) -> None:
    currency, month, _, digits = EXPECTED[code]
    pack = get_pack(code)
    assert pack.code == code
    assert pack.default_currency == currency
    assert pack.fiscal_year_start_month == month
    assert pack.name == NAMES[code]
    assert pack.tariff.import_digits == digits
    assert pack.tariff.export_digits == digits
    assert get_pack(code.lower()) is pack


@pytest.mark.parametrize("code", EXPECTED)
def test_ac4_sources_cited(code: str) -> None:
    research = EXPECTED[code][2]
    sources = get_pack(code).sources
    assert any(f"docs/product/research/global/{research}" in s for s in sources)
    # the research file plus at least one official tariff site
    assert len(sources) >= 2
    assert all(s.startswith("https://") for s in sources)


class _Codes:
    async def codes(self) -> list[str]:
        return []


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="IN", timezone="Asia/Kolkata")


async def test_ac3_country_pack_list_has_the_seven() -> None:
    """`GET /country-packs` returns `CountryPackService.list()`, which lists every registered pack."""
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    service = CountryPackService(ctx, _Codes(), _Tenants(), None, None)  # type: ignore[arg-type]
    listed = {item.code for item in (await service.list()).items}
    assert set(EXPECTED) <= listed


async def test_ac3_get_country_packs_route_lists_the_seven(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    """The real `GET /api/v1/country-packs` route, schema and permission dependency."""
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    service = CountryPackService(ctx, _Codes(), _Tenants(), None, None)  # type: ignore[arg-type]
    app.dependency_overrides[get_country_pack_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )
    r = await client.get("/api/v1/country-packs")
    assert r.status_code == 200, r.text
    assert set(EXPECTED) <= {item["code"] for item in r.json()["items"]}
