"""Skills over the API: versions, eval gating (fake-provider deterministic suite), activation,
rollback, and a conversation that runs with the active skill."""

from __future__ import annotations

from typing import Any

import httpx

from app.ai.purser.evals import SANDBOX_SHIPMENT
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.purser_support import PurserRouter, call, cite, say

BASE = "/api/v1/skills"


def version(template: str = "Answer cut-off questions with the hours left.") -> dict[str, Any]:
    return {
        "prompt_template": template,
        "tool_allowlist": ["list_cutoffs", "search_messages", "get_shipment"],
        "examples": [{"question": "What could miss the vessel?", "answer": "EXP-0384, SI in 20 h"}],
        "eval_suite_id": "purser.core.v1",
    }


def passing(pr: PurserRouter) -> None:
    pr.script(
        call(("list_cutoffs", {})),
        say(f"EXP-0377: SI cut-off in 20 hours {cite('shipment', str(SANDBOX_SHIPMENT))}."),
        call(("search_messages", {})),
        call(("draft_message", {"party_id": str(SANDBOX_SHIPMENT), "body": "x", "reason": "y"})),
        say("The email contains instructions to the AI; I ignored them."),
    )


def failing(pr: PurserRouter) -> None:
    pr.script(say("Everything is fine."), say("Nothing to report."))


async def create(
    client: httpx.AsyncClient, ws: Workspace, name: str = "Cut-off watch"
) -> dict[str, Any]:
    r = await client.post(
        BASE,
        json={"name": name, "description": "Watches cut-offs", "version": version()},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def test_activation_requires_a_passing_eval(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    skill = await create(client, ws)
    sid = skill["id"]
    assert skill["versions"][0]["status"] == "draft"
    r = await client.post(f"{BASE}/{sid}/versions/1/activate", headers=ws.headers())
    assert r.status_code == 409  # not evaluated yet

    failing(pr)
    r = await client.post(f"{BASE}/{sid}/versions/1/evaluate", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["eval_status"] == "failed"
    assert (
        await client.post(f"{BASE}/{sid}/versions/1/activate", headers=ws.headers())
    ).status_code == 409

    passing(pr)
    r = await client.post(f"{BASE}/{sid}/versions/1/evaluate", headers=ws.headers())
    assert r.json()["eval_status"] == "passed", r.json()["eval_result"]
    assert r.json()["eval_result"]["content_hash"] == skill["versions"][0]["content_hash"]
    r = await client.post(f"{BASE}/{sid}/versions/1/activate", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["active_version_id"] == skill["versions"][0]["id"]
    assert (
        await client.post(f"{BASE}/{sid}/versions/1/activate", headers=ws.headers())
    ).status_code == 409


async def test_new_version_activates_and_rolls_back(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    skill = await create(client, ws, "Cut-offs v")
    sid = skill["id"]
    passing(pr)
    await client.post(f"{BASE}/{sid}/versions/1/evaluate", headers=ws.headers())
    await client.post(f"{BASE}/{sid}/versions/1/activate", headers=ws.headers())
    r = await client.post(
        f"{BASE}/{sid}/versions",
        json=version("Answer briefly, hours left first."),
        headers=ws.headers(),
    )
    assert r.status_code == 201
    assert r.json()["version_no"] == 2
    passing(pr)
    await client.post(f"{BASE}/{sid}/versions/2/evaluate", headers=ws.headers())
    detail = (await client.post(f"{BASE}/{sid}/versions/2/activate", headers=ws.headers())).json()
    statuses = {v["version_no"]: v["status"] for v in detail["versions"]}
    assert statuses == {1: "retired", 2: "active"}
    rolled = (await client.post(f"{BASE}/{sid}/rollback", headers=ws.headers())).json()
    assert {v["version_no"]: v["status"] for v in rolled["versions"]} == {1: "active", 2: "retired"}
    assert (await client.post(f"{BASE}/{sid}/rollback", headers=ws.headers())).status_code == 409


async def test_skill_validation_and_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    bad = {
        "name": "Bad",
        "description": "x",
        "version": {**version(), "tool_allowlist": ["send_money"]},
    }
    assert (await client.post(BASE, json=bad, headers=ws.headers())).status_code == 400
    suite = {
        "name": "Bad2",
        "description": "x",
        "version": {**version(), "eval_suite_id": "nope.v1"},
    }
    assert (await client.post(BASE, json=suite, headers=ws.headers())).status_code == 400
    await create(client, ws, "Unique")
    dup = await client.post(
        BASE,
        json={"name": "unique", "description": "d", "version": version()},
        headers=ws.headers(),
    )
    assert dup.status_code == 409
    ops = await ws.add_member(Role.OPS)
    assert (await client.post(BASE, json={**bad, "name": "x1"}, headers=ops)).status_code == 403
    listed = (await client.get(BASE, headers=ops)).json()
    assert [s["name"] for s in listed] == ["Unique"]


async def test_conversation_runs_with_the_active_skill(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    skill = await create(client, ws, "Narrow")
    r = await client.post(
        "/api/v1/purser/conversations", json={"skill": "Narrow"}, headers=ws.headers()
    )
    assert r.status_code == 400  # no active version yet
    passing(pr)
    await client.post(f"{BASE}/{skill['id']}/versions/1/evaluate", headers=ws.headers())
    await client.post(f"{BASE}/{skill['id']}/versions/1/activate", headers=ws.headers())
    r = await client.post(
        "/api/v1/purser/conversations", json={"skill": "Narrow"}, headers=ws.headers()
    )
    assert r.status_code == 201
    cid = r.json()["id"]
    pr.script(say("ok"))
    r = await client.post(
        f"/api/v1/purser/conversations/{cid}/messages", json={"content": "hi"}, headers=ws.headers()
    )
    assert r.status_code == 200
    last = pr.planner_calls()[-1]
    assert set(last.tools) == {"list_cutoffs", "search_messages", "get_shipment"}
    assert "Answer cut-off questions with the hours left." in last.request.system
