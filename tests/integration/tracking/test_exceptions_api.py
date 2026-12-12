"""Exception plans: options from our records (incl. a cheaper freight alternative), wording by a
model or templates, a person picks one and it becomes drafts, tasks and timers."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from fastapi import FastAPI

from app.ai.readers.recovery_wording import RecoveryWordingReader
from app.ai.router.router import ModelRouter
from app.api.deps import get_recovery_writer
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import Role
from app.services.recovery_wording import ReaderRecoveryWriter
from tests.integration.conftest import Workspace
from tests.integration.tracking.api_support import URL, booked_shipment, party, quote_body
from tests.integration.tracking.support import rows


async def _plan(client: httpx.AsyncClient, ws: Workspace, sid: str, kind: str) -> httpx.Response:
    return await client.post(
        f"{URL}/{sid}/exceptions/plan", json={"kind": kind}, headers=ws.headers()
    )


async def _with_alternative(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    s = await booked_shipment(client, ws)
    forwarder = await party(client, ws, "Synthetic Forwarding GmbH", "freight_forwarder")
    r = await client.post(
        "/api/v1/freight-quotes",
        json=quote_body(forwarder, ocean="1500", transit_days=19),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return {**s, "forwarder": forwarder, "quote": r.json()}


async def test_rolled_container_plan_has_three_options_with_consequences(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _with_alternative(client, ws)
    r = await _plan(client, ws, s["id"], "rolled_container")
    assert r.status_code == 201, r.text
    plan = r.json()
    assert r.headers["ETag"] == 'W/"1"'
    assert plan["status"] == "open"
    assert plan["wording"] == "template"
    keys = [o["key"] for o in plan["options"]]
    assert keys == ["priority_loading", "next_sailing", "rebook_other_carrier"]
    priority, nxt, rebook = plan["options"]
    assert (priority["cost"], priority["cost_note"], priority["delay_days"]) == (None, "unknown", 0)
    assert (nxt["cost"], nxt["cost_note"], nxt["delay_days"]) == (None, "none", 7)
    assert nxt["buyer_impact"] == "major"
    assert nxt["buyer_impact_label"] == "Significant delay for the buyer"
    # Landed: 1500 + 250.50 + 180 + 45 + 210 = 2185.50; no current quote -> full landed.
    assert rebook["cost"] == {"amount": "2185.5000", "currency": "USD"}
    assert rebook["cost_note"] == "landed"
    assert rebook["quote_id"] == s["quote"]["id"]
    assert rebook["title"] == "Rebook with Synthetic Forwarding GmbH"
    roles = [m["recipient"] for m in rebook["messages"]]
    assert roles == ["quote_provider", "booked_carrier", "customer"]
    assert rebook["messages"][0]["party_id"] == s["forwarder"]
    assert "SYNBK1" in rebook["messages"][1]["body"]
    assert all("agent" not in m["body"].lower() for o in plan["options"] for m in o["messages"])

    # Planning again refreshes the open plan instead of adding one.
    again = (await _plan(client, ws, s["id"], "rolled_container")).json()
    assert again["id"] == plan["id"]
    assert again["version"] == 2
    listed = (await client.get(f"{URL}/{s['id']}/exceptions", headers=ws.headers())).json()
    assert [p["id"] for p in listed] == [plan["id"]]


async def test_choosing_an_option_creates_drafts_tasks_and_timers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await _with_alternative(client, ws)
    plan = (await _plan(client, ws, s["id"], "rolled_container")).json()
    url = f"{URL}/{s['id']}/exceptions/{plan['id']}"

    stale = await client.post(
        f"{url}/choose",
        json={"option": "rebook_other_carrier"},
        headers={**ws.headers(), "If-Match": 'W/"9"'},
    )
    assert stale.status_code == 412
    unknown = await client.post(f"{url}/choose", json={"option": "monitor"}, headers=ws.headers())
    assert unknown.status_code == 400

    r = await client.post(
        f"{url}/choose",
        json={"option": "rebook_other_carrier"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "resolved"
    assert done["chosen_option"] == "rebook_other_carrier"
    assert done["chosen_by"] is not None
    outcome = done["outcome"]
    assert len(outcome["approval_ids"]) == 3
    assert outcome["skipped_messages"] == []
    assert len(outcome["task_ids"]) == 1
    assert len(outcome["timer_ids"]) == 1

    approvals = await rows(
        ws,
        "SELECT action_type, status, recipient_party_id, automation FROM approvals"
        " WHERE subject_id = :id ORDER BY created_at",
        id=uuid.UUID(s["id"]),
    )
    # All three are created in one transaction, so created_at ties: compare without order.
    assert sorted((a[0], a[1], a[3]) for a in approvals) == sorted(
        [
            ("send_message", "pending", "live_tracking"),
            ("send_message", "pending", "live_tracking"),
            ("send_buyer_update", "pending", "live_tracking"),
        ]
    )
    assert s["forwarder"] in {str(a[2]) for a in approvals if a[0] == "send_message"}
    # Nothing was sent: no outbox items before a person approves.
    outbox = await rows(
        ws, "SELECT count(*) FROM outbox WHERE subject_id = :id", id=uuid.UUID(s["id"])
    )
    assert outbox[0][0] == 0
    tasks = await rows(
        ws, "SELECT title, source FROM tasks WHERE id = :id", id=uuid.UUID(outcome["task_ids"][0])
    )
    assert tasks[0][1] == "ai"
    assert "Rebook" in tasks[0][0]

    again = await client.post(
        f"{url}/choose", json={"option": "next_sailing"}, headers=ws.headers()
    )
    assert again.status_code == 409


async def test_delay_plans_and_missing_contacts(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    plan = (await _plan(client, ws, s["id"], "eta_slip")).json()
    assert [o["key"] for o in plan["options"]] == ["inform_buyer", "expedite_on_arrival", "monitor"]
    r = await client.post(
        f"{URL}/{s['id']}/exceptions/{plan['id']}/choose",
        json={"option": "monitor"},
        headers=ws.headers(),
    )
    assert r.json()["outcome"]["approval_ids"] == []
    assert len(r.json()["outcome"]["timer_ids"]) == 1


async def test_ai_wording_is_used_when_the_model_answers(
    app: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    router: ModelRouter,
    fake_llm: FakeLLMProvider,
) -> None:
    app.dependency_overrides[get_recovery_writer] = lambda: ReaderRecoveryWriter(
        RecoveryWordingReader(router)
    )
    s = await booked_shipment(client, ws)
    fake_llm.push(
        "recovery_wording",
        {
            "messages": [
                {
                    "option": "inform_buyer",
                    "recipient": "customer",
                    "topic": "buyer",
                    "subject": "Shipment update",
                    "body": "Dear buyer, the arrival is now expected later. Kind regards,",
                }
            ]
        },
    )
    plan = (await _plan(client, ws, s["id"], "eta_slip")).json()
    assert plan["wording"] == "ai"
    inform = plan["options"][0]
    assert inform["messages"][0]["subject"] == "Shipment update"
    # The slot the model didn't word keeps the template.
    expedite = plan["options"][1]
    assert expedite["messages"][0]["recipient"] == "booked_carrier"
    assert "SYNBK1" in expedite["messages"][0]["body"]


async def test_permissions_and_not_found(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{s['id']}/exceptions", headers=viewer)).status_code == 403
    r = await client.post(
        f"{URL}/{s['id']}/exceptions/plan", json={"kind": "eta_slip"}, headers=viewer
    )
    assert r.status_code == 403
    missing = await client.get(f"{URL}/{s['id']}/exceptions/{uuid.uuid4()}", headers=ws.headers())
    assert missing.status_code == 404
    assert (await _plan(client, ws, str(uuid.uuid4()), "eta_slip")).status_code == 404
    bad = await client.post(
        f"{URL}/{s['id']}/exceptions/plan", json={"kind": "nope"}, headers=ws.headers()
    )
    assert bad.status_code == 422
    plan = (await _plan(client, ws, s["id"], "missed_cutoff")).json()
    got = await client.get(f"{URL}/{s['id']}/exceptions/{plan['id']}", headers=ws.headers())
    assert got.status_code == 200
    assert got.headers["ETag"] == 'W/"1"'
    assert [o["key"] for o in got.json()["options"]] == ["late_acceptance", "next_sailing"]
