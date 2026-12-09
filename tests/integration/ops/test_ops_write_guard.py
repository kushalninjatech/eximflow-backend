"""Writes on `/ops/v1` are deny-by-default (#168 review): a reviewer can read but not write unless
the endpoint widens its roles. No write route exists yet, so trivial probes are mounted with the
real router-level guards."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, FastAPI

from app.api.ops.deps import ops_write_roles
from app.api.ops.v1.router import OPS_GUARDS
from app.core.platform_ops_constants import OperatorRole
from tests.integration.ops.conftest import PersonFactory

probe = APIRouter(tags=["ops"], dependencies=OPS_GUARDS)


@probe.post("/_probe", summary="Probe a default write")
async def probe_default_write() -> dict[str, str]:
    return {"ok": "default"}


@probe.post("/_probe_widened", summary="Probe a widened write")
@ops_write_roles(OperatorRole.REVIEWER, OperatorRole.OPERATOR)
async def probe_widened_write() -> dict[str, str]:
    return {"ok": "widened"}


@probe.delete("/_probe", summary="Probe a delete")
async def probe_delete() -> dict[str, str]:
    return {"ok": "deleted"}


async def test_reviewers_cannot_write_by_default(
    app: FastAPI, client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    app.include_router(probe, prefix="/ops/v1")
    reviewer = await make_person(OperatorRole.REVIEWER)
    operator = await make_person(OperatorRole.OPERATOR)

    # Reads stay open to every operator role.
    assert (await client.get("/ops/v1/me", headers=reviewer.headers(staff_org))).status_code == 200

    for method in ("POST", "DELETE"):
        r = await client.request(method, "/ops/v1/_probe", headers=reviewer.headers(staff_org))
        assert r.status_code == 403, r.text
        assert r.headers["content-type"] == "application/problem+json"
        assert r.json()["details"] == {"code": "operator_only"}
        r = await client.request(method, "/ops/v1/_probe", headers=operator.headers(staff_org))
        assert r.status_code == 200, r.text

    # An endpoint that widens its roles lets the reviewer in.
    r = await client.post("/ops/v1/_probe_widened", headers=reviewer.headers(staff_org))
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": "widened"}

    # The write guard runs after the operator check: a reviewer without step-up gets 401.
    r = await client.post("/ops/v1/_probe", headers=reviewer.headers(staff_org, mfa=False))
    assert r.status_code == 401
    assert r.json()["details"]["code"] == "step_up_required"
