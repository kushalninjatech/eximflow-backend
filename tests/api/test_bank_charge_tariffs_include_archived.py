"""`GET /bank-accounts/{id}/charge-tariffs?include_archived=true` (#1014): owners and admins
only (`ensure_can_see_archived`), through the real service and its dependency, no database."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.api.deps import get_current_user
from app.api.deps.bank_charge_tariffs import get_bank_charge_tariff_service
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.services.bank_charge_tariff_service import BankChargeTariffService

ACCOUNT = uuid.uuid4()
URL = f"/api/v1/bank-accounts/{ACCOUNT}/charge-tariffs"


class StubTariffs:
    def __init__(self) -> None:
        self.calls: list[bool] = []

    async def for_account(self, _account: uuid.UUID, *, include_archived: bool) -> list[Any]:
        self.calls.append(include_archived)
        return []


def _user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.test",
        permissions=permissions_for(role),
    )


@pytest.fixture
def tariffs(app: FastAPI) -> StubTariffs:
    stub = StubTariffs()

    def build(current: CurrentUser = Depends(get_current_user)):
        service = BankChargeTariffService(
            TenantContext(tenant_id=current.tenant_id, actor_type=ActorType.HUMAN),
            tariffs=stub,  # type: ignore[arg-type]
            audit=None,  # type: ignore[arg-type]
            events=None,  # type: ignore[arg-type]
            permissions=current.permissions,
        )

        async def account(_id: uuid.UUID) -> None:
            return None

        service._account = account  # type: ignore[method-assign,assignment]
        return service

    app.dependency_overrides[get_bank_charge_tariff_service] = build
    return stub


@pytest.mark.parametrize("role", [Role.FINANCE])
async def test_finance_cannot_list_archived(
    app: FastAPI, client: httpx.AsyncClient, tariffs: StubTariffs, role: Role
) -> None:
    app.dependency_overrides[get_current_user] = lambda: _user(role)
    assert (await client.get(URL, params={"include_archived": "true"})).status_code == 403
    assert tariffs.calls == []
    assert (await client.get(URL)).status_code == 200
    assert tariffs.calls == [False]


@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN])
async def test_owner_and_admin_list_archived(
    app: FastAPI, client: httpx.AsyncClient, tariffs: StubTariffs, role: Role
) -> None:
    app.dependency_overrides[get_current_user] = lambda: _user(role)
    assert (await client.get(URL, params={"include_archived": "true"})).status_code == 200
    assert tariffs.calls == [True]
