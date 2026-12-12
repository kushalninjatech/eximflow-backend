"""Bank charge dispute endpoints without a database (#876, RCP-01): routing, permissions per
role, validation, `If-Match` on DELETE and the 409 codes from the service, with the service
replaced through a dependency override."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user
from app.api.deps.bank_charge_disputes import get_bank_charge_dispute_service
from app.core.constants import Role
from app.core.exceptions import ConflictError
from app.core.money_at_risk_constants import ChargeDisputeOutcome
from app.core.permissions import Permission, permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.bank_charge_dispute import BankChargeDisputeRead

API = "/api/v1"
PAYMENT = str(uuid.uuid4())
DISPUTE = str(uuid.uuid4())
URL = f"{API}/payments/{PAYMENT}/charge-disputes"
BODY: dict[str, Any] = {
    "outcome": "refunded",
    "refunded_amount": "21.35",
    "answered_on": "2026-12-05",
    "bank_reference": "REV-7781",
    "notes": "Refund of excess inward charges per our letter of 20 Nov",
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


def _read(**kw: Any) -> BankChargeDisputeRead:
    values: dict[str, Any] = {
        "id": uuid.UUID(DISPUTE),
        "payment_id": uuid.UUID(PAYMENT),
        "outcome": ChargeDisputeOutcome.REFUNDED,
        "currency": "USD",
        "refunded_amount": Decimal("21.35"),
        "answered_on": date(2026, 12, 5),
        "bank_reference": "REV-7781",
        "notes": None,
        "archived_at": None,
        "version": 1,
        "created_at": datetime(2026, 12, 9, 6, 30, tzinfo=UTC),
        **kw,
    }
    return BankChargeDisputeRead(**values)


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.error: ConflictError | None = None

    async def list(self, *args: Any, **kw: Any) -> list[BankChargeDisputeRead]:
        self.calls.append(("list", args, kw))
        return [_read()]

    async def create(self, *args: Any, **kw: Any) -> BankChargeDisputeRead:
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
    app.dependency_overrides[get_bank_charge_dispute_service] = lambda: service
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
    assert listed.json()[0]["refunded_amount"] == "21.3500"
    assert listed.json()[0]["outcome"] == "refunded"
    created = await client.post(URL, json=BODY)
    assert created.status_code == 201, created.text
    assert created.json()["currency"] == "USD"
    declined = await client.post(URL, json={"outcome": "declined", "answered_on": "2026-12-06"})
    assert declined.status_code == 201, declined.text
    archived = await client.delete(f"{URL}/{DISPUTE}", headers={"If-Match": 'W/"3"'})
    assert archived.status_code == 204, archived.text

    (
        (_, list_args, list_kw),
        (_, create_args, _),
        (_, declined_args, _),
        (_, archive_args, archive_kw),
    ) = fake.calls
    assert list_args == (uuid.UUID(PAYMENT),)
    assert list_kw == {"include_archived": True}
    assert create_args[0] == uuid.UUID(PAYMENT)
    assert create_args[1].outcome is ChargeDisputeOutcome.REFUNDED
    assert create_args[1].refunded_amount == Decimal("21.35")
    assert create_args[1].bank_reference == "REV-7781"
    assert declined_args[1].outcome is ChargeDisputeOutcome.DECLINED
    assert declined_args[1].refunded_amount is None
    assert archive_args == (uuid.UUID(PAYMENT), uuid.UUID(DISPUTE))
    assert archive_kw == {"expected_version": 3}


@pytest.mark.parametrize(
    ("role", "method", "url", "body"),
    [
        (Role.OPERATIONS, "GET", URL, None),
        (Role.ADMIN, "POST", URL, BODY),
        (Role.ADMIN, "DELETE", f"{URL}/{DISPUTE}", None),
        (Role.OPERATIONS, "POST", URL, BODY),
        (Role.SALES, "GET", URL, None),
        (Role.VIEWER, "DELETE", f"{URL}/{DISPUTE}", None),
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
    "body",
    [
        {"outcome": "refunded", "answered_on": "2026-12-05"},  # refunded without an amount
        {"outcome": "declined", "refunded_amount": "5", "answered_on": "2026-12-06"},
        {**BODY, "refunded_amount": "0"},
        {**BODY, "refunded_amount": "-1"},
        {**BODY, "refunded_amount": "1.23456"},
        {**BODY, "bank_reference": "R" * 121},
        {**BODY, "notes": "x" * 501},
        {**BODY, "outcome": "pending"},
        {key: v for key, v in BODY.items() if key != "answered_on"},
        {**BODY, "unknown": 1},
    ],
)
async def test_validation(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, body: dict[str, Any]
) -> None:
    as_(app, Role.FINANCE)
    r = await client.post(URL, json=body)
    assert r.status_code == 422, r.text
    assert fake.calls == []


async def test_delete_needs_if_match(app: FastAPI, client: httpx.AsyncClient, fake: Fake) -> None:
    as_(app, Role.FINANCE)
    r = await client.delete(f"{URL}/{DISPUTE}")
    assert r.status_code == 428, r.text
    assert fake.calls == []


@pytest.mark.parametrize(
    "code", ["dispute_exists", "no_bank_charges", "refund_above_charges", "already_archived"]
)
async def test_conflicts_mapped(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, code: str
) -> None:
    as_(app, Role.FINANCE)
    fake.error = ConflictError("conflict", details={"code": code})
    r = await client.post(URL, json=BODY)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == code
    r = await client.delete(f"{URL}/{DISPUTE}", headers={"If-Match": 'W/"1"'})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == code
