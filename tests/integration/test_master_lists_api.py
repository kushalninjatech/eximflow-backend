"""Master lists (SET-10; ADR 0255): the workspace's own units, package types and places."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.masters.support import ok, problem, with_etag

URL = "/api/v1/master-lists"
UNIT = {
    "code": "BAG50",
    "name": "Bag of 50 kg",
    "unit_kind": "weight",
    "base_code": "KGM",
    "factor_to_base": "50",
}
CRATE = {
    "code": "CRT-L",
    "name": "Large crate",
    "length_cm": "120.0",
    "width_cm": "80",
    "height_cm": "100",
    "tare_kg": "35.5",
}
ICD = {
    "code": "ICDXYZ",
    "name": "Inland depot XYZ",
    "country_code": "IN",
    "place_kind": "icd",
    "nearest_port": "INNSA",
}


async def _post(
    client: httpx.AsyncClient, ws: Workspace, kind: str, body: dict[str, Any], **hdr: str
) -> httpx.Response:
    return await client.post(f"{URL}/{kind}", json=body, headers={**ws.headers(), **hdr})


async def _codes(client: httpx.AsyncClient, ws: Workspace, kind: str, **params: Any) -> list[str]:
    rows = await ok(await client.get(f"{URL}/{kind}", params=params, headers=ws.headers()))
    return [r["code"] for r in rows["items"]]


async def test_ac1_create_a_unit_and_list_it(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await _post(client, ws, "units", UNIT)
    created = await ok(r, 201)
    assert created["kind"] == "unit"
    assert created["factor_to_base"] == "50"
    assert created["version"] == 1
    assert r.headers["ETag"] == 'W/"1"'
    assert await _codes(client, ws, "units") == ["BAG50"]
    assert await _codes(client, ws, "ports") == []
    crate = await ok(await _post(client, ws, "package_types", CRATE), 201)
    assert crate["tare_kg"] == "35.5"
    assert crate["length_cm"] == "120"
    icd = await ok(await _post(client, ws, "ports", ICD), 201)
    assert icd["place_kind"] == "icd"
    assert icd["kind"] == "place"


async def test_ac2_standard_and_taken_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    problem(await _post(client, ws, "units", {**UNIT, "code": "KGM"}), 409, "code_is_standard")
    problem(await _post(client, ws, "ports", {**ICD, "code": "innsa"}), 409, "code_is_standard")
    problem(
        await _post(client, ws, "package_types", {**CRATE, "code": "CT"}), 409, "code_is_standard"
    )
    await ok(await _post(client, ws, "units", UNIT), 201)
    problem(await _post(client, ws, "units", UNIT), 409, "code_taken")
    # The same code in another kind is a different entry.
    await ok(await _post(client, ws, "package_types", {**CRATE, "code": "BAG50"}), 201)


async def test_ac3_field_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    def fields(body: dict[str, Any]) -> set[str]:
        return {str(e["loc"][-1]) for e in body["errors"]}

    stray = await _post(client, ws, "units", {**UNIT, "tare_kg": "1"})
    assert fields(problem(stray, 422)) == {"tare_kg"}
    stray = await _post(client, ws, "ports", {**ICD, "factor_to_base": "2"})
    assert fields(problem(stray, 422)) == {"factor_to_base"}
    wrong_kind = await _post(client, ws, "units", {**UNIT, "base_code": "MTQ"})
    assert fields(problem(wrong_kind, 422)) == {"base_code"}
    unknown = await _post(client, ws, "units", {**UNIT, "base_code": "ZZZ"})
    assert fields(problem(unknown, 422)) == {"base_code"}
    bad_port = await _post(client, ws, "ports", {**ICD, "nearest_port": "ZZZZZ"})
    assert fields(problem(bad_port, 422)) == {"nearest_port"}
    bad_country = await _post(client, ws, "ports", {**ICD, "country_code": "ZZ"})
    assert fields(problem(bad_country, 422)) == {"country_code"}
    missing = await _post(client, ws, "units", {"code": "NOPE1", "name": "x"})
    assert {"unit_kind", "base_code", "factor_to_base"} <= fields(problem(missing, 422))


async def test_ac4_if_match_archive_and_restore(client: httpx.AsyncClient, ws: Workspace) -> None:
    entry = await ok(await _post(client, ws, "units", UNIT), 201)
    url = f"{URL}/units/{entry['id']}"
    assert (await client.patch(url, json={"name": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(url, json={"name": "x"}, headers=with_etag(ws.headers(), 9))
    assert stale.status_code == 412
    edited = await ok(
        await client.patch(
            url, json={"name": "Sack", "factor_to_base": "25.5"}, headers=with_etag(ws.headers(), 1)
        )
    )
    assert (edited["name"], edited["factor_to_base"], edited["version"]) == ("Sack", "25.5", 2)
    bad = await client.patch(url, json={"tare_kg": "2"}, headers=with_etag(ws.headers(), 2))
    assert bad.status_code == 422
    # The entry's kind must match the URL.
    wrong = await client.patch(
        f"{URL}/ports/{entry['id']}", json={"name": "x"}, headers=with_etag(ws.headers(), 2)
    )
    assert wrong.status_code == 404

    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    gone = await client.delete(url, headers=with_etag(ws.headers(), 2))
    assert gone.status_code == 204
    assert await _codes(client, ws, "units") == []
    assert await _codes(client, ws, "units", include_archived="true") == ["BAG50"]
    assert (
        await client.patch(url, json={"name": "y"}, headers=with_etag(ws.headers(), 3))
    ).status_code == 409
    # A live entry took the code meanwhile: restoring is refused.
    await ok(await _post(client, ws, "units", UNIT), 201)
    problem(await client.post(f"{url}/restore", headers=ws.headers()), 409, "code_taken")
    again = await client.get(f"{URL}/units", headers=ws.headers())
    live = (await ok(again))["items"][0]
    await client.delete(f"{URL}/units/{live['id']}", headers=with_etag(ws.headers(), 1))
    restored = await ok(await client.post(f"{url}/restore", headers=ws.headers()))
    assert restored["archived_at"] is None
    assert restored["version"] == 4
    assert await _codes(client, ws, "units") == ["BAG50"]
    assert (await client.post(f"{url}/restore", headers=ws.headers())).status_code == 400


async def test_ac5_audit_event_and_idempotency(client: httpx.AsyncClient, ws: Workspace) -> None:
    key = {"Idempotency-Key": f"ml-{uuid.uuid4()}"}
    first = await ok(await _post(client, ws, "units", UNIT, **key), 201)
    replay = await ok(await _post(client, ws, "units", UNIT, **key), 201)
    assert replay["id"] == first["id"]
    assert await _codes(client, ws, "units") == ["BAG50"]
    url = f"{URL}/units/{first['id']}"
    await ok(await client.patch(url, json={"name": "N"}, headers=with_etag(ws.headers(), 1)))
    await client.delete(url, headers=with_etag(ws.headers(), 2))
    await ok(await client.post(f"{url}/restore", headers=ws.headers()))
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        params = {"id": uuid.UUID(first["id"])}
        audit = (
            await s.execute(
                text("SELECT action FROM audit_log WHERE subject_id = :id ORDER BY created_at"),
                params,
            )
        ).scalars()
        events = (
            await s.execute(
                text("SELECT type FROM domain_events WHERE subject_id = :id ORDER BY created_at"),
                params,
            )
        ).scalars()
        assert list(audit) == ["create", "update", "archive", "restore"]
        assert list(events) == [
            "master_list.created",
            "master_list.updated",
            "master_list.archived",
            "master_list.restored",
        ]


async def test_ac7_trade_read_member_reads_but_cannot_write(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entry = await ok(await _post(client, ws, "units", UNIT), 201)
    viewer = await ws.add_member(Role.VIEWER)
    listed = await client.get(f"{URL}/units", headers=viewer)
    assert [r["code"] for r in (await ok(listed))["items"]] == ["BAG50"]
    posted = await client.post(f"{URL}/units", json={**UNIT, "code": "BAG25"}, headers=viewer)
    assert posted.status_code == 403
    url = f"{URL}/units/{entry['id']}"
    assert (
        await client.patch(url, json={"name": "x"}, headers=with_etag(viewer, 1))
    ).status_code == 403
    assert (await client.delete(url, headers=with_etag(viewer, 1))).status_code == 403
    assert (await client.post(f"{url}/restore", headers=viewer)).status_code == 403


async def test_patch_code_rules_and_noop_patch(client: httpx.AsyncClient, ws: Workspace) -> None:
    first = await ok(await _post(client, ws, "units", UNIT), 201)
    other = await ok(await _post(client, ws, "units", {**UNIT, "code": "BAG25"}), 201)
    url = f"{URL}/units/{other['id']}"
    problem(
        await client.patch(url, json={"code": "KGM"}, headers=with_etag(ws.headers(), 1)),
        409,
        "code_is_standard",
    )
    problem(
        await client.patch(url, json={"code": first["code"]}, headers=with_etag(ws.headers(), 1)),
        409,
        "code_taken",
    )
    # A PATCH that changes nothing keeps the version (and writes no audit row).
    same = await ok(
        await client.patch(url, json={"name": other["name"]}, headers=with_etag(ws.headers(), 1))
    )
    assert same["version"] == 1
    # Archiving a live entry answers 204.
    gone = await client.delete(f"{URL}/units/{first['id']}", headers=with_etag(ws.headers(), 1))
    assert gone.status_code == 204
