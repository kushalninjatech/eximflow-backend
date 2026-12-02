"""Bridge keys (ADR 0115): shown once, hashed at rest, scoped to the bridge routes, rotated with
an overlap, revoked at once, per workspace. All data is synthetic."""

from __future__ import annotations

import hashlib

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.tally.support import (
    BRIDGE,
    KEYS,
    TALLY,
    bridge,
    execute,
    lease,
    new_key,
    register,
    scalar,
)


async def test_a_new_key_is_shown_once_and_stored_as_a_hash(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = await new_key(client, ws, "Accounts PC")
    token = created["token"]
    assert token.startswith(f"{created['hint']}.")
    assert created["state"] == "active"
    assert created["label"] == "Accounts PC"

    listed = (await client.get(KEYS, headers=ws.headers())).json()["items"]
    assert [k["id"] for k in listed] == [created["id"]]
    assert "token" not in listed[0]
    stored = await scalar(
        ws, "SELECT secret_hash FROM tally_bridge_keys WHERE id = :id", id=created["id"]
    )
    assert stored == hashlib.sha256(token.encode()).hexdigest()
    assert token.split(".", 1)[1] not in str(listed)
    audit = await scalar(
        ws,
        "SELECT summary FROM audit_log WHERE subject_id = :id AND action = 'create'",
        id=created["id"],
    )
    assert audit == f"Tally bridge key {created['hint']} created"
    assert token not in audit


async def test_the_key_registers_the_bridge_and_records_last_use(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = await new_key(client, ws)
    registered = await register(client, created["token"], companies=["A Synthetic Co", "B Co"])
    assert registered["machine_name"] == "SYNTH-TALLY-PC"
    assert registered["sync_enabled"] is False
    [key] = (await client.get(KEYS, headers=ws.headers())).json()["items"]
    assert key["last_used_at"] is not None
    assert key["bridge_id"] == registered["bridge_id"]
    status = (await client.get(TALLY, headers=ws.headers())).json()
    assert status["connection"] == "online"
    assert status["bridges"][0]["companies"] == ["A Synthetic Co", "B Co"]
    assert status["active_keys"] == 1


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer ",
        "Bearer not-a-key",
        "Bearer eftb_abcdefghijklmnop.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "Basic dXNlcjpwYXNz",
    ],
)
async def test_bridge_routes_refuse_anything_but_a_valid_key(
    client: httpx.AsyncClient, header: str | None
) -> None:
    headers = {"Authorization": header} if header else {}
    r = await client.get(f"{BRIDGE}/jobs", headers=headers)
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_a_user_token_is_not_a_bridge_key_and_a_bridge_key_is_not_a_user_token(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = (await new_key(client, ws))["token"]
    assert (await client.get(f"{BRIDGE}/jobs", headers=ws.headers())).status_code == 401
    assert (await client.get(TALLY, headers=bridge(token))).status_code == 401
    assert (await client.get("/api/v1/parties", headers=bridge(token))).status_code == 401


async def test_a_wrong_secret_for_a_real_key_id_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = (await new_key(client, ws))["token"]
    key_id, secret = token.split(".", 1)
    forged = f"{key_id}.{'A' if secret[0] != 'A' else 'B'}{secret[1:]}"
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(forged))).status_code == 401


async def test_revoking_stops_the_key_at_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    created = await new_key(client, ws)
    await register(client, created["token"])
    r = await client.post(f"{KEYS}/{created['id']}/revoke", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "revoked"
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(created["token"]))).status_code == 401
    again = await client.post(f"{KEYS}/{created['id']}/revoke", headers=ws.headers())
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "key_revoked"
    rotate = await client.post(f"{KEYS}/{created['id']}/rotate", headers=ws.headers())
    assert rotate.status_code == 409


async def test_rotation_overlaps_then_the_old_key_stops(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = await new_key(client, ws)
    await register(client, old["token"])
    r = await client.post(
        f"{KEYS}/{old['id']}/rotate", json={"overlap_hours": 2}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["token"] != old["token"]
    assert new["label"] == old["label"]
    # Both work during the overlap.
    await register(client, old["token"])
    await register(client, new["token"])
    keys = {k["id"]: k for k in (await client.get(KEYS, headers=ws.headers())).json()["items"]}
    assert keys[old["id"]]["state"] == "expiring"
    assert keys[old["id"]]["replaced_by_id"] == new["id"]
    assert keys[new["id"]]["state"] == "active"

    # Once the overlap ends the old key is refused (expired), the new one keeps working.
    await execute(
        ws,
        "UPDATE tally_bridge_keys SET expires_at = now() - interval '1 minute' WHERE id = :id",
        id=old["id"],
    )
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(old["token"]))).status_code == 401
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(new["token"]))).status_code == 200
    keys = {k["id"]: k for k in (await client.get(KEYS, headers=ws.headers())).json()["items"]}
    assert keys[old["id"]]["state"] == "expired"
    refused = await client.post(f"{KEYS}/{old['id']}/rotate", headers=ws.headers())
    assert refused.json()["details"]["code"] == "key_expired"


async def test_rotating_without_overlap_stops_the_old_key_now(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = await new_key(client, ws)
    r = await client.post(
        f"{KEYS}/{old['id']}/rotate", json={"overlap_hours": 0}, headers=ws.headers()
    )
    assert r.status_code == 201
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(old["token"]))).status_code == 401


async def test_leasing_before_registering_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = (await new_key(client, ws))["token"]
    r = await client.get(f"{BRIDGE}/jobs", headers=bridge(token))
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "bridge_not_registered"


async def test_keys_belong_to_their_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await new_key(client, ws)
    theirs = await new_key(client, other_ws)
    listed = (await client.get(KEYS, headers=ws.headers())).json()["items"]
    assert [k["id"] for k in listed] == [mine["id"]]
    for action in ("rotate", "revoke"):
        r = await client.post(f"{KEYS}/{theirs['id']}/{action}", headers=ws.headers())
        assert r.status_code == 404
    # A key works only for its own workspace: other_ws's bridge sees other_ws's data.
    registered = await register(client, theirs["token"])
    status = (await client.get(TALLY, headers=ws.headers())).json()
    assert status["bridges"] == []
    status_other = (await client.get(TALLY, headers=other_ws.headers())).json()
    assert [b["id"] for b in status_other["bridges"]] == [registered["bridge_id"]]
    # Their bridge only gets their own work (a names export, since their sync is off).
    leased = await lease(client, theirs["token"])
    assert [i["op"] for job in leased["jobs"] for i in job["items"]] == ["masters.export"]


@pytest.mark.parametrize(
    ("role", "code"),
    [(Role.ADMIN, 201), (Role.FINANCE, 403), (Role.SALES, 403), (Role.VIEWER, 403)],
)
async def test_only_owners_and_admins_manage_keys(
    client: httpx.AsyncClient, ws: Workspace, role: Role, code: int
) -> None:
    headers = await ws.add_member(role)
    r = await client.post(KEYS, json={"label": "x"}, headers=headers)
    assert r.status_code == code
    if code == 403:
        assert (await client.get(KEYS, headers=headers)).status_code == 403


async def test_key_label_is_validated(client: httpx.AsyncClient, ws: Workspace) -> None:
    for body in ({}, {"label": ""}, {"label": "x" * 101}, {"label": "ok", "extra": 1}):
        r = await client.post(KEYS, json=body, headers=ws.headers())
        assert r.status_code == 422, body
    r = await client.post(
        f"{KEYS}/{(await new_key(client, ws))['id']}/rotate",
        json={"overlap_hours": 500},
        headers=ws.headers(),
    )
    assert r.status_code == 422
