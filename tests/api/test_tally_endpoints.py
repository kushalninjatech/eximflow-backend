"""Tally endpoints without a database (ADR 0115-0117): services and auth replaced via dependency
overrides; the bridge routes' key check runs for real up to the point it would need the
database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_tally_bridge_service, get_tally_service
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.core.tally_constants import SyncKind, SyncSource, TallySyncStatus
from app.schemas.auth import CurrentUser
from app.schemas.tally import (
    BridgeRegistered,
    ItemStatus,
    JobResult,
    JobResultRead,
    LeaseResponse,
    RetryRequest,
    SyncItemRead,
    SyncLogPage,
)
from tests.openapi_spec import openapi_spec

API = "/api/v1"
TALLY = f"{API}/integrations/tally"
BRIDGE = f"{API}/bridge/tally"


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


class FakeTally:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def sync_log(self, **kw: Any) -> SyncLogPage:
        self.calls.append(("sync_log", kw))
        return SyncLogPage(items=[], next_cursor=None)

    async def retry(self, item_id: uuid.UUID, data: RetryRequest) -> SyncItemRead:
        self.calls.append(("retry", {"item_id": item_id, "data": data}))
        now = datetime(2026, 12, 2, tzinfo=UTC)
        return SyncItemRead(
            id=item_id,
            kind=SyncKind.SALES_VOUCHER,
            kind_label="Sales voucher",
            source_type="invoice",
            source_id=uuid.uuid4(),
            source_ref="INV/26-27/0001",
            party_id=None,
            status=TallySyncStatus.PENDING,
            status_label="Waiting",
            attempts=0,
            generation=1,
            next_attempt_at=now,
            depends_on_id=None,
            error_code=None,
            error_message=None,
            tally_errors=[],
            tally_id=None,
            voucher_type=None,
            voucher_number=None,
            voucher_date=None,
            sent=None,
            last_attempt_at=None,
            succeeded_at=None,
            created_at=now,
            updated_at=now,
            can_retry=False,
        )


class FakeBridge:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def register(self, data: Any) -> BridgeRegistered:
        self.calls.append(("register", data))
        return BridgeRegistered(
            bridge_id=uuid.uuid4(),
            machine_name=data.machine_name,
            company=None,
            sync_enabled=False,
            poll_after_s=30,
        )

    async def lease(self, limit: int | None) -> LeaseResponse:
        self.calls.append(("lease", limit))
        return LeaseResponse(jobs=[], poll_after_s=30)

    async def report(self, job_id: uuid.UUID, result: JobResult) -> JobResultRead:
        self.calls.append(("report", (job_id, result)))
        return JobResultRead(
            job_id=job_id,
            items=[ItemStatus(id=i.id, status=TallySyncStatus.SUCCEEDED) for i in result.items],
            released=[],
        )


@pytest.fixture
def tally(app: FastAPI) -> FakeTally:
    service = FakeTally()
    app.dependency_overrides[get_tally_service] = lambda: service
    return service


@pytest.fixture
def bridge(app: FastAPI) -> FakeBridge:
    service = FakeBridge()
    app.dependency_overrides[get_tally_bridge_service] = lambda: service
    return service


def as_role(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


async def test_sync_log_passes_filters_and_paging(
    app: FastAPI, client: httpx.AsyncClient, tally: FakeTally
) -> None:
    as_role(app, Role.FINANCE)
    source = uuid.uuid4()
    r = await client.get(
        f"{TALLY}/sync-log",
        params={
            "status": "failed",
            "kind": "receipt_voucher",
            "source_type": "payment_allocation",
            "source_id": str(source),
            "limit": 5,
            "cursor": "abc",
        },
    )
    assert r.status_code == 200, r.text
    [(name, kw)] = tally.calls
    assert name == "sync_log"
    assert kw == {
        "status": TallySyncStatus.FAILED,
        "kind": SyncKind.RECEIPT_VOUCHER,
        "source_type": SyncSource.PAYMENT_ALLOCATION,
        "source_id": source,
        "cursor": "abc",
        "limit": 5,
    }


@pytest.mark.parametrize(
    "params", [{"status": "nope"}, {"kind": "ledgerz"}, {"limit": 0}, {"limit": 201}]
)
async def test_sync_log_refuses_bad_filters(
    app: FastAPI, client: httpx.AsyncClient, tally: FakeTally, params: dict[str, Any]
) -> None:
    as_role(app, Role.OWNER)
    assert (await client.get(f"{TALLY}/sync-log", params=params)).status_code == 422
    assert tally.calls == []


@pytest.mark.parametrize(
    ("role", "path", "method", "code"),
    [
        (Role.VIEWER, "", "get", 403),
        (Role.SALES, "/sync-log", "get", 403),
        (Role.OPERATIONS, "/mappings", "get", 403),
        (Role.ADMIN, "/mappings", "put", 403),
        (Role.FINANCE, "/bridge-keys", "get", 403),
        (Role.FINANCE, "/bridge-keys", "post", 403),
        (Role.VIEWER, f"/sync-log/{uuid.uuid4()}/retry", "post", 403),
        (Role.SALES, "/masters/refresh", "post", 403),
    ],
)
async def test_roles_without_permission_are_refused_before_the_service(
    app: FastAPI,
    client: httpx.AsyncClient,
    tally: FakeTally,
    role: Role,
    path: str,
    method: str,
    code: int,
) -> None:
    as_role(app, role)
    r = await client.request(method.upper(), f"{TALLY}{path}", json={})
    assert r.status_code == code
    assert tally.calls == []


async def test_retry_body_is_optional_and_strict(
    app: FastAPI, client: httpx.AsyncClient, tally: FakeTally
) -> None:
    as_role(app, Role.FINANCE)
    item = uuid.uuid4()
    r = await client.post(f"{TALLY}/sync-log/{item}/retry")
    assert r.status_code == 200, r.text
    assert r.json()["generation"] == 1
    assert tally.calls[0][1]["data"] == RetryRequest()
    confirm = await client.post(f"{TALLY}/sync-log/{item}/retry", json={"confirm_in_tally": True})
    assert confirm.status_code == 200
    assert tally.calls[1][1]["data"] == RetryRequest(confirm_in_tally=True)
    bad = await client.post(f"{TALLY}/sync-log/{item}/retry", json={"force": True})
    assert bad.status_code == 422


async def test_mappings_put_needs_if_match(
    app: FastAPI, client: httpx.AsyncClient, tally: FakeTally
) -> None:
    as_role(app, Role.OWNER)

    async def update(data: Any, *, expected_version: int) -> Any:
        raise AssertionError("not reached")

    tally.update_mappings = update  # type: ignore[attr-defined]
    r = await client.put(f"{TALLY}/mappings", json={})
    assert r.status_code == 428


async def test_bridge_routes_wire_through_to_the_service(
    client: httpx.AsyncClient, bridge: FakeBridge
) -> None:
    r = await client.post(
        f"{BRIDGE}/register",
        json={"machine_name": "SYNTH-PC", "bridge_version": "0.1.0", "companies": ["A Co"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["machine_name"] == "SYNTH-PC"
    assert (await client.get(f"{BRIDGE}/jobs", params={"limit": 7})).json()["jobs"] == []
    job = uuid.uuid4()
    item = uuid.uuid4()
    r = await client.post(
        f"{BRIDGE}/jobs/{job}/result",
        json={"items": [{"id": str(item), "outcome": "created", "tally_id": "7"}]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [{"id": str(item), "status": "succeeded"}]
    names = [c[0] for c in bridge.calls]
    assert names == ["register", "lease", "report"]
    assert bridge.calls[1][1] == 7


@pytest.mark.parametrize(
    "body",
    [
        {"machine_name": "", "bridge_version": "0.1.0"},
        {"machine_name": "PC", "bridge_version": "0.1.0", "companies": ["x"] * 51},
        {"machine_name": "PC", "bridge_version": "0.1.0", "secret": "x"},
        {"machine_name": "PC"},
    ],
)
async def test_register_body_is_strict(
    client: httpx.AsyncClient, bridge: FakeBridge, body: dict[str, Any]
) -> None:
    assert (await client.post(f"{BRIDGE}/register", json=body)).status_code == 422
    assert bridge.calls == []


@pytest.mark.parametrize("limit", [0, 101])
async def test_lease_limit_bounds(
    client: httpx.AsyncClient, bridge: FakeBridge, limit: int
) -> None:
    assert (await client.get(f"{BRIDGE}/jobs", params={"limit": limit})).status_code == 422


@pytest.mark.parametrize(
    "authorization",
    [None, "Bearer nope", "Bearer fake:org:user", "Token eftb_x"],
)
async def test_bridge_routes_refuse_without_a_well_formed_key(
    client: httpx.AsyncClient, authorization: str | None
) -> None:
    headers = {"Authorization": authorization} if authorization else {}
    for method, path in (
        ("GET", "/jobs"),
        ("POST", "/register"),
        ("POST", f"/jobs/{uuid.uuid4()}/result"),
    ):
        r = await client.request(method, f"{BRIDGE}{path}", headers=headers, json={})
        assert r.status_code == 401, (method, path, r.text)
        assert "bridge key" in r.json()["detail"]


def test_bridge_routes_use_their_own_security_scheme(app: FastAPI) -> None:
    spec = openapi_spec()
    schemes = spec["components"]["securitySchemes"]
    assert "TallyBridgeKey" in schemes
    for path, ops in spec["paths"].items():
        for op in ops.values():
            security = {next(iter(s)) for s in op.get("security", [])}
            if path.startswith("/api/v1/bridge/tally"):
                assert security == {"TallyBridgeKey"}, path
            elif security:
                assert "TallyBridgeKey" not in security, path


def test_tally_routes_carry_the_screen_tag(app: FastAPI) -> None:
    spec = openapi_spec()
    tally_paths = [p for p in spec["paths"] if "/tally" in p]
    assert len(tally_paths) == 15  # + reviews, reviews/{id}/resolve (#675), sync (#29)
    for path in tally_paths:
        for op in spec["paths"][path].values():
            # Sync now (#29) also serves the integrations list (SET-13).
            assert "TLY-01" in op["x-screens"], path


def test_lease_and_result_round_trip_money_exactly() -> None:
    raw = {
        "jobs": [
            {
                "id": str(uuid.uuid4()),
                "company": "C",
                "lease_expires_at": datetime(2026, 12, 2, tzinfo=UTC).isoformat(),
                "items": [
                    {
                        "id": str(uuid.uuid4()),
                        "op": "voucher.create",
                        "voucher": {
                            "type": "Sales",
                            "number": "1",
                            "date": "2026-11-20",
                            "narration": "n",
                            "entries": [
                                {"ledger": "A", "side": "debit", "amount": "1000000.10"},
                                {"ledger": "B", "side": "credit", "amount": "1000000.10"},
                            ],
                        },
                    }
                ],
            }
        ],
        "poll_after_s": 30,
    }
    dumped = LeaseResponse.model_validate(raw).model_dump(mode="json")
    entries = dumped["jobs"][0]["items"][0]["voucher"]["entries"]
    assert [e["amount"] for e in entries] == ["1000000.10", "1000000.10"]


async def test_a_large_names_export_fits_the_result_body_limit(
    client: httpx.AsyncClient, bridge: FakeBridge
) -> None:
    names = [
        {"name": f"Synthetic Ledger {n:05d} " + "x" * 60, "parent": "Sundry Debtors"}
        for n in range(15_000)
    ]
    body = {
        "items": [
            {
                "id": str(uuid.uuid4()),
                "outcome": "exported",
                "masters": {"ledger": names, "group": [], "voucher_type": [], "stock_item": []},
            }
        ]
    }
    r = await client.post(f"{BRIDGE}/jobs/{uuid.uuid4()}/result", json=body)
    assert r.status_code == 200, r.text[:200]
    # Other bridge routes keep the default 1 MB.
    big = await client.post(
        f"{BRIDGE}/register",
        json={"machine_name": "PC", "bridge_version": "1", "companies": ["x" * 2_000_000]},
    )
    assert big.status_code == 413
