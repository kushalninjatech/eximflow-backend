"""Bank charge tariff endpoints without a database (#672, SET-04): routing, permissions per role,
validation, `If-Match` on DELETE and the 409 codes from the service, with the service replaced
through a dependency override."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user
from app.api.deps.bank_charge_tariffs import get_bank_charge_tariff_service
from app.core.constants import Role
from app.core.exceptions import ConflictError
from app.core.permissions import Permission, permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.bank_charge_tariff import BankChargeTariffRead

API = "/api/v1"
ACCOUNT = str(uuid.uuid4())
TARIFF = str(uuid.uuid4())
URL = f"{API}/bank-accounts/{ACCOUNT}/charge-tariffs"
BODY: dict[str, Any] = {
    "currency": "usd",
    "flat_amount": "10.00",
    "percent": "0.1000",
    "min_amount": "15.00",
    "max_amount": "50.00",
    "tax_percent": "18.00",
    "effective_from": "2026-11-01",
    "notes": "Inward remittance charges per bank letter 2026-10",
}


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


def _read(**kw: Any) -> BankChargeTariffRead:
    values: dict[str, Any] = {
        "id": uuid.UUID(TARIFF),
        "bank_account_id": uuid.UUID(ACCOUNT),
        "currency": "USD",
        "flat_amount": Decimal("10"),
        "percent": Decimal("0.1"),
        "min_amount": Decimal("15"),
        "max_amount": Decimal("50"),
        "tax_percent": Decimal("18"),
        "effective_from": date(2026, 11, 1),
        "notes": None,
        "archived_at": None,
        "version": 1,
        "created_at": datetime(2026, 12, 9, 6, 30, tzinfo=UTC),
        **kw,
    }
    return BankChargeTariffRead(**values)


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.error: ConflictError | None = None

    async def list(self, *args: Any, **kw: Any) -> list[BankChargeTariffRead]:
        self.calls.append(("list", args, kw))
        return [_read()]

    async def create(self, *args: Any, **kw: Any) -> BankChargeTariffRead:
        self.calls.append(("create", args, kw))
        if self.error is not None:
            raise self.error
        return _read()

    async def archive(self, *args: Any, **kw: Any) -> None:
        self.calls.append(("archive", args, kw))
        if self.error is not None:
            raise self.error


@pytest.fixture
def fake(app: FastAPI) -> Fake:
    service = Fake()
    app.dependency_overrides[get_bank_charge_tariff_service] = lambda: service
    return service


def as_(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


def test_roles_hold_the_permissions_the_ticket_assumes() -> None:
    assert Permission.FINANCE_READ not in permissions_for(Role.OPERATIONS)
    assert Permission.FINANCE_WRITE not in permissions_for(Role.ADMIN)
    assert Permission.FINANCE_WRITE in permissions_for(Role.FINANCE)


async def test_routes_reach_the_service(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_(app, Role.FINANCE)
    listed = await client.get(URL, params={"include_archived": "true"})
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["flat_amount"] == "10.0000"
    created = await client.post(URL, json=BODY)
    assert created.status_code == 201, created.text
    assert created.json()["tax_percent"] == "18.0000"
    archived = await client.delete(f"{URL}/{TARIFF}", headers={"If-Match": 'W/"3"'})
    assert archived.status_code == 204, archived.text

    (_, list_args, list_kw), (_, create_args, _), (_, archive_args, archive_kw) = fake.calls
    assert list_args == (uuid.UUID(ACCOUNT),)
    assert list_kw == {"include_archived": True}
    assert create_args[0] == uuid.UUID(ACCOUNT)
    assert create_args[1].currency == "USD"
    assert create_args[1].percent == Decimal("0.1000")
    assert archive_args == (uuid.UUID(ACCOUNT), uuid.UUID(TARIFF))
    assert archive_kw == {"expected_version": 3}


@pytest.mark.parametrize(
    ("role", "method", "url", "body"),
    [
        (Role.OPERATIONS, "GET", URL, None),
        (Role.ADMIN, "POST", URL, BODY),
        (Role.ADMIN, "DELETE", f"{URL}/{TARIFF}", None),
        (Role.OPERATIONS, "POST", URL, BODY),
        (Role.VIEWER, "DELETE", f"{URL}/{TARIFF}", None),
    ],
)
async def test_permissions_come_first(
    app: FastAPI,
    client: httpx.AsyncClient,
    fake: Fake,
    role: Role,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_(app, role)
    r = await client.request(method, url, json=body, headers={"If-Match": 'W/"1"'})
    assert r.status_code == 403, r.text
    assert fake.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"min_amount": "60.00"},  # above max_amount
        {"percent": "100.5"},
        {"tax_percent": "101"},
        {"flat_amount": "-1"},
        {"currency": "US"},
        {"notes": "x" * 501},
        {"unknown": 1},
    ],
)
async def test_validation(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, change: dict[str, Any]
) -> None:
    as_(app, Role.FINANCE)
    r = await client.post(URL, json={**BODY, **change})
    assert r.status_code == 422, r.text
    assert fake.calls == []


async def test_delete_needs_if_match(app: FastAPI, client: httpx.AsyncClient, fake: Fake) -> None:
    as_(app, Role.FINANCE)
    r = await client.delete(f"{URL}/{TARIFF}")
    assert r.status_code == 428, r.text
    assert fake.calls == []


@pytest.mark.parametrize("code", ["tariff_not_latest", "bank_account_archived", "already_archived"])
async def test_conflicts_mapped(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, code: str
) -> None:
    as_(app, Role.FINANCE)
    fake.error = ConflictError("conflict", details={"code": code})
    r = await client.post(URL, json=BODY)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == code
    r = await client.delete(f"{URL}/{TARIFF}", headers={"If-Match": 'W/"1"'})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == code
