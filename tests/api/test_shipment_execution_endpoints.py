"""Shipment execution endpoints without a database (C2): permissions per role, If-Match handling
and request validation run before any service (ADRs 0090-0093)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_idempotency_service,
    get_packing_list_reader,
    get_packing_list_service,
    get_party_document_requirement_service,
    get_shipment_service,
    get_shipment_summary_service,
    get_shipping_instructions_service,
    get_transport_document_service,
    get_vgm_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser

SID = uuid.UUID("01936f1e-0000-7000-8000-000000000001")
XID = uuid.UUID("01936f1e-0000-7000-8000-000000000002")
S = f"/api/v1/shipments/{SID}"
P = f"/api/v1/parties/{SID}/document-requirements"


class Recorder:
    """Any service: records the call and stops (the tests look at what ran before it)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)

        async def call(*_: Any, **__: Any) -> Any:
            self.calls.append(name)
            raise RuntimeError("stop here")

        return call


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="x@example.test",
        permissions=permissions_for(role),
    )


class PassThrough:
    """Idempotency without a database: just run the write."""

    async def run(self, key: str | None, **kw: Any) -> Any:
        return await kw["call"]()


@pytest.fixture
def services(app: FastAPI) -> Recorder:
    rec = Recorder()

    def provide() -> Recorder:
        return rec

    app.dependency_overrides[get_idempotency_service] = PassThrough
    for dep in (
        get_shipment_service,
        get_shipment_summary_service,
        get_transport_document_service,
        get_packing_list_service,
        get_packing_list_reader,
        get_vgm_service,
        get_party_document_requirement_service,
        get_shipping_instructions_service,
    ):
        app.dependency_overrides[dep] = provide
    return rec


def as_role(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


VGM = {"method": "method_1", "verified_gross_mass": "12600", "signatory": {"name": "A Person"}}
WRITES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", f"{S}/bookings/{XID}/rollover",
     {"vessel_name": "V", "voyage_no": "1", "etd": "2027-01-01T00:00:00Z", "reason": "r"}),
    ("POST", f"{S}/bookings/{XID}/cancel", {"reason": "r"}),
    ("DELETE", f"{S}/containers/{XID}", None),
    ("PATCH", f"{S}/containers/{XID}/contents/{XID}", {"packages_count": 1}),
    ("DELETE", f"{S}/containers/{XID}/contents/{XID}", None),
    ("POST", f"{S}/containers/{XID}/vgm", VGM),
    ("PUT", f"{S}/packing-list", {"packages": []}),
    ("POST", f"{S}/packing-list/finalize", None),
    ("POST", f"{S}/transport-documents", {}),
    ("PATCH", f"{S}/transport-documents/{XID}", {}),
    ("POST", f"{S}/transport-documents/{XID}/approve-draft", None),
    ("POST", f"{S}/transport-documents/{XID}/issue", {"issue_date": "2027-01-02"}),
    ("POST", f"{S}/transport-documents/{XID}/release", {"method": "telex_release"}),
    ("PATCH", f"{S}/milestones/{XID}", {"remark": "x"}),
    ("DELETE", f"{S}/milestones/{XID}", None),
    ("POST", f"{S}/requirements", {"document_type_code": "COA", "needed_by_stage": "docs"}),
    ("PATCH", f"{S}/requirements/COA", {"note": "x"}),
]  # fmt: skip
READS = [
    f"{S}/summary",
    f"{S}/lines/{XID}",
    f"{S}/packing-list",
    f"{S}/transport-documents",
    f"{S}/transport-documents/{XID}",
]


@pytest.mark.parametrize(("method", "url", "body"), WRITES)
@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_roles_without_trade_write_are_refused(
    client: httpx.AsyncClient,
    app: FastAPI,
    services: Recorder,
    role: Role,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_role(app, role)
    r = await client.request(method, url, json=body)
    assert r.status_code == 403, r.text
    assert services.calls == []


@pytest.mark.parametrize(("method", "url", "body"), WRITES)
async def test_malformed_if_match_is_412_before_the_service(
    client: httpx.AsyncClient,
    app: FastAPI,
    services: Recorder,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_role(app, Role.OPS)
    r = await client.request(method, url, json=body, headers={"If-Match": "v7"})
    assert r.status_code == 412, r.text
    assert services.calls == []


@pytest.mark.parametrize("url", READS)
async def test_reads_are_open_to_finance(
    client: httpx.AsyncClient, app: FastAPI, services: Recorder, url: str
) -> None:
    as_role(app, Role.FINANCE)
    r = await client.get(url)
    assert r.status_code == 500  # the recorder stops after the permission check passed
    assert services.calls


async def test_summary_needs_trade_read(client: httpx.AsyncClient, app: FastAPI) -> None:
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="x@example.test",
        permissions=frozenset(),
    )
    assert (await client.get(f"{S}/summary")).status_code == 403


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("POST", f"{S}/bookings/{XID}/rollover", {"vessel_name": "V", "voyage_no": "1"}),
        ("POST", f"{S}/bookings/{XID}/cancel", {}),
        ("POST", f"{S}/containers/{XID}/vgm", {**VGM, "verified_gross_mass": None}),
        ("PUT", f"{S}/packing-list", {"packages": [{"package_from": 1}]}),
        ("POST", f"{S}/transport-documents", {"document_type_code": "XYZ"}),
        ("POST", f"{S}/transport-documents/{XID}/release", {"method": "fax"}),
        ("POST", f"{S}/requirements", {"document_type_code": "COA"}),
        ("POST", P, {"document_type_code": "C"}),
        ("POST", "/api/v1/shipments/not-a-uuid/packing-list/finalize", None),
    ],
)  # fmt: skip
async def test_invalid_requests_are_422(
    client: httpx.AsyncClient,
    app: FastAPI,
    services: Recorder,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_role(app, Role.OPS)
    r = await client.request(method, url, json=body)
    assert r.status_code == 422, r.text
    assert services.calls == []


async def test_buyer_rules_are_master_data(
    client: httpx.AsyncClient, app: FastAPI, services: Recorder
) -> None:
    as_role(app, Role.FINANCE)  # master:read, not master:write
    assert (await client.post(P, json={"document_type_code": "COO"})).status_code == 403
    assert (await client.get(P)).status_code == 500
    as_role(app, Role.OPS)
    r = await client.patch(f"{P}/{XID}", json={"wording": "x"})
    assert r.status_code == 428
    r = await client.delete(f"{P}/{XID}")
    assert r.status_code == 428
    assert services.calls == ["list"]


@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_sending_the_si_needs_trade_write_and_decide(
    client: httpx.AsyncClient, app: FastAPI, services: Recorder, role: Role
) -> None:
    as_role(app, role)
    r = await client.post(f"{S}/send-shipping-instructions", json={})
    assert r.status_code == 403
    assert services.calls == []
    as_role(app, Role.OPS)
    r = await client.post(f"{S}/send-shipping-instructions", json={"channel": "fax"})
    assert r.status_code == 422
