"""The subject access matrix: every generic endpoint checks the role's permission for the kind of
record, the record's existence in the caller's workspace, and that a written record is live."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, party, shipment

pytestmark = pytest.mark.asyncio


def _comment(subject_type: str, subject_id: str) -> dict[str, object]:
    return {"subject_type": subject_type, "subject_id": subject_id, "body": "Check the VGM"}


async def test_other_workspaces_record_is_not_found(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await party(client, other_ws)
    for method, url, body in (
        ("GET", f"{API}/comments?subject_type=party&subject_id={theirs['id']}", None),
        ("POST", f"{API}/comments", _comment("party", theirs["id"])),
        ("GET", f"{API}/files?subject_type=party&subject_id={theirs['id']}", None),
        ("GET", f"{API}/tasks?subject_type=party&subject_id={theirs['id']}", None),
        ("GET", f"{API}/interactions?subject_type=party&subject_id={theirs['id']}", None),
        ("GET", f"{API}/audit?subject_type=party&subject_id={theirs['id']}", None),
    ):
        r = await client.request(method, url, json=body, headers=ws.headers())
        assert r.status_code == 404, (url, r.text)


async def test_missing_record_is_not_found(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{API}/comments", json=_comment("shipment", str(uuid.uuid4())), headers=ws.headers()
    )
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_unknown_subject_type_is_a_validation_error(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(
        f"{API}/comments?subject_type=spaceship&subject_id={uuid.uuid4()}", headers=ws.headers()
    )
    assert r.status_code == 422


@pytest.mark.parametrize(
    ("role", "read", "write"),
    [
        (Role.ADMIN, 200, 201),
        (Role.OPS, 200, 201),
        (Role.FINANCE, 200, 403),
        (Role.VIEWER, 200, 403),
    ],
)
async def test_shipment_sub_resources_follow_trade_permissions(
    client: httpx.AsyncClient, ws: Workspace, role: Role, read: int, write: int
) -> None:
    s = await shipment(client, ws)
    headers = await ws.add_member(role)
    r = await client.get(
        f"{API}/comments?subject_type=shipment&subject_id={s['id']}", headers=headers
    )
    assert r.status_code == read, r.text
    r = await client.post(f"{API}/comments", json=_comment("shipment", s["id"]), headers=headers)
    assert r.status_code == write, r.text
    r = await client.post(
        f"{API}/tasks",
        json={"subject_type": "shipment", "subject_id": s["id"], "title": "Book truck"},
        headers=headers,
    )
    assert r.status_code == write, r.text


@pytest.mark.parametrize(
    ("role", "status"), [(Role.OPS, 403), (Role.VIEWER, 403), (Role.FINANCE, 404)]
)
async def test_finance_records_are_finance_only(
    client: httpx.AsyncClient, ws: Workspace, role: Role, status: int
) -> None:
    """Ops and viewers are refused before existence is checked (nothing leaks); finance gets
    past the permission and finds no such invoice."""
    headers = await ws.add_member(role)
    r = await client.get(
        f"{API}/comments?subject_type=invoice&subject_id={uuid.uuid4()}", headers=headers
    )
    assert r.status_code == status


async def test_party_sub_resources_follow_master_data_permissions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    r = await client.get(f"{API}/files?subject_type=party&subject_id={p['id']}", headers=finance)
    assert r.status_code == 200
    r = await client.post(f"{API}/comments", json=_comment("party", p["id"]), headers=finance)
    assert r.status_code == 403


async def test_archived_record_takes_no_new_sub_resources(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    r = await client.delete(
        f"{API}/parties/{p['id']}", headers={**ws.headers(), "If-Match": f'W/"{p["version"]}"'}
    )
    assert r.status_code == 204, r.text
    r = await client.post(f"{API}/comments", json=_comment("party", p["id"]), headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "subject_archived"
    # History of an archived record stays readable.
    r = await client.get(
        f"{API}/comments?subject_type=party&subject_id={p['id']}", headers=ws.headers()
    )
    assert r.status_code == 200


async def test_unauthenticated_calls_are_refused(client: httpx.AsyncClient) -> None:
    for url in (
        f"{API}/tasks",
        f"{API}/notifications",
        f"{API}/exports",
        f"{API}/search?q=EXP",
        f"{API}/lookup?ref=EXP-1",
    ):
        assert (await client.get(url)).status_code == 401, url
