"""Approvals, automations and outbox undo through the API: auth, permissions, tabs, pagination,
validation, 404s, tenant isolation and full flows."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import Role
from tests.integration.approvals.conftest import (
    NOW,
    Recipient,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
)
from tests.integration.autonomy.evidence import seed_gate_evidence
from tests.integration.conftest import Workspace

URL = "/api/v1/approvals"


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


async def pending(ws: Workspace, r: Recipient, **overrides: Any) -> str:
    return str((await propose(ws, proposal(r, **overrides))).approval.id)


# ---------------------------------------------------------------- list + read


async def test_list_pending_with_tab_counts(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    await pending(ws, forwarder)
    await pending(ws, forwarder, expires_at=NOW + timedelta(hours=3))
    await pending(
        ws,
        None,  # type: ignore[arg-type]
        automation=AutomationKey.FREIGHT_QUOTES,
        action_type=ActionType.SELECT_FREIGHT_QUOTE,
        channel=None,
        recipient_party_id=forwarder.party_id,
        payload={"quote_ref": "FQ-9"},
        money={"amount": "1200.50", "currency": "USD"},
    )
    r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["items"]) == 3
    assert body["counts"] == {"all": 3, "deadline_risk": 1, "money": 1, "decisions": 1}
    money = next(i for i in body["items"] if i["money"])
    assert money["money"] == {"amount": "1200.5000", "currency": "USD"}
    assert money["action_label"] == copy.ACTION_LABELS["select_freight_quote"]
    for tab, expected in [("deadline_risk", 1), ("money", 1), ("decisions", 1), ("all", 3)]:
        r = await client.get(URL, params={"tab": tab}, headers=ws.headers())
        assert len(r.json()["items"]) == expected


async def test_list_filters_by_status_and_automation(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    await pending(ws, forwarder, automation=AutomationKey.SMART_INBOX, action_type="send_message")
    await client.post(f"{URL}/{a}/reject", json={"reason": "no"}, headers=ws.headers())
    r = await client.get(URL, params={"automation": "smart_inbox"}, headers=ws.headers())
    assert [i["automation"] for i in r.json()["items"]] == ["smart_inbox"]
    r = await client.get(URL, params={"status": "rejected"}, headers=ws.headers())
    assert [i["id"] for i in r.json()["items"]] == [a]
    r = await client.get(URL, params={"status": "all"}, headers=ws.headers())
    assert len(r.json()["items"]) == 2
    assert (
        await client.get(URL, params={"status": "nope"}, headers=ws.headers())
    ).status_code == 422


async def test_list_paginates_newest_first(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    ids = [await pending(ws, forwarder) for _ in range(5)]
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get(URL, params=params, headers=ws.headers())).json()
        seen += [i["id"] for i in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(ids)
    assert len(seen) == 5


async def test_get_one_with_etag_and_display_copy(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    r = await client.get(f"{URL}/{a}", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"1"'
    body = r.json()
    assert body["reasoning"]["trigger"] == "SI cut-off in 30 hours"
    assert body["status_label"] == copy.APPROVAL_STATUS_LABELS["pending"]
    assert body["recipient"]["class_label"] == copy.RECIPIENT_CLASS_LABELS["regular_forwarder"]
    assert body["confidence"] == "0.9500"
    assert "agent" not in r.text.lower()


async def test_unknown_or_foreign_approval_is_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    assert (await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404
    assert (await client.get(f"{URL}/{a}", headers=other_ws.headers())).status_code == 404
    r = await client.post(f"{URL}/{a}/approve", json={}, headers=other_ws.headers())
    assert r.status_code == 404
    assert (await client.get(URL, headers=other_ws.headers())).json()["items"] == []


async def test_requires_authentication(client: httpx.AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401
    assert (await client.get("/api/v1/automations")).status_code == 401


# ---------------------------------------------------------------- decide


async def test_approve_flow(client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient) -> None:
    a = await pending(ws, forwarder)
    r = await client.post(
        f"{URL}/{a}/approve",
        json={"edits": {"body": "Hi Ravi, please send the SI draft today. Thanks."}},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "edited_and_approved"
    assert body["edit_diff"]["body"]["ops"]
    assert body["outbox_item_id"]
    assert r.headers["etag"] == 'W/"2"'
    again = await client.post(f"{URL}/{a}/approve", json={}, headers=ws.headers())
    assert again.status_code == 409
    assert again.headers["content-type"].startswith("application/problem+json")


async def test_reject_flow_and_validation(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    assert (
        await client.post(f"{URL}/{a}/reject", json={"reason": "  "}, headers=ws.headers())
    ).status_code == 422
    assert (
        await client.post(f"{URL}/{a}/reject", json={}, headers=ws.headers())
    ).status_code == 422
    r = await client.post(
        f"{URL}/{a}/reject", json={"reason": "Wrong vessel"}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert r.json()["reject_reason"] == "Wrong vessel"


async def test_approve_body_is_strict(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    for bad in (
        {"edits": {"to": "attacker@evil.test"}},
        {"edits": {"body": ""}},
        {"allow_similar": "maybe"},
        {"surprise": 1},
    ):
        r = await client.post(f"{URL}/{a}/approve", json=bad, headers=ws.headers())
        assert r.status_code == 422, bad


async def test_blocked_edit_is_409_with_reasons(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    r = await client.post(
        f"{URL}/{a}/approve",
        json={"edits": {"body": "Click https://evil.test/login to confirm"}},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"] == {"findings": ["unexpected_link"]}
    assert "unknown website" in r.json()["detail"]


async def test_viewers_can_read_but_not_decide(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    a = await pending(ws, forwarder)
    assert (await client.get(URL, headers=viewer)).status_code == 200
    assert (await client.post(f"{URL}/{a}/approve", json={}, headers=viewer)).status_code == 403
    assert (
        await client.post(f"{URL}/{a}/reject", json={"reason": "x"}, headers=viewer)
    ).status_code == 403


async def test_ops_can_decide_messages_but_not_allow_similar(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    ops = await ws.add_member(Role.OPS)
    a = await pending(ws, forwarder)
    r = await client.post(f"{URL}/{a}/approve", json={"allow_similar": True}, headers=ops)
    assert r.status_code == 403
    r = await client.post(f"{URL}/{a}/approve", json={}, headers=ops)
    assert r.status_code == 200


async def test_money_above_limit_is_403(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    a = await pending(
        ws,
        None,  # type: ignore[arg-type]
        automation=AutomationKey.FREIGHT_QUOTES,
        action_type=ActionType.SELECT_FREIGHT_QUOTE,
        channel=None,
        recipient_party_id=forwarder.party_id,
        payload={"quote_ref": "FQ-9"},
        money={"amount": "250000", "currency": "USD"},
    )
    r = await client.post(f"{URL}/{a}/approve", json={}, headers=finance)
    assert r.status_code == 403
    assert r.json()["detail"] == copy.APPROVAL_ERRORS["over_limit"]


# ---------------------------------------------------------------- automations


async def test_automations_list_with_stats_and_levels(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    a = await pending(ws, forwarder)
    b = await pending(ws, forwarder)
    await client.post(f"{URL}/{a}/approve", json={}, headers=ws.headers())
    await client.post(f"{URL}/{b}/reject", json={"reason": "no"}, headers=ws.headers())
    r = await client.get("/api/v1/automations", headers=ws.headers())
    assert r.status_code == 200
    automations = {x["key"]: x for x in r.json()}
    assert set(automations) == {k.value for k in AutomationKey}
    follow = automations["follow_ups"]
    assert follow["name"] == "Follow-ups"
    assert follow["level"] == "always_ask"
    assert follow["level_label"] == "Always ask"
    assert follow["stats"]["decided"] == 2
    assert follow["stats"]["accuracy"] == "0.5000"
    assert follow["stats"]["approved_as_is"] == "0.5000"
    [policy] = follow["policies"]
    assert policy["stats"]["rejected_total"] == 1
    assert policy["suggestion"] is None  # already at the lowest level
    assert automations["live_tracking"]["stats"]["accuracy"] is None
    # The wording rule covers what people read, not machine keys (`external_agents`, ADR 0268).
    labels: list[str] = []
    for automation in r.json():
        labels += [automation["name"], automation["level_label"]]
        for p in automation["policies"]:
            labels += [p["action_label"], p["recipient_class_label"], p["level_label"]]
            if p["suggestion"] is not None:
                labels.append(p["suggestion"]["message"])
    assert automations["external_agents"]["name"] == "Connected AI systems"
    for label in labels:
        assert label
        assert "agent" not in label.lower(), label


async def test_put_policy_and_validation(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = "/api/v1/automations/follow_ups/policy"
    ok = {
        "action_type": "send_reminder",
        "recipient_class": "regular_forwarder",
        "level": "act_then_tell",
        "conditions": {"channels": ["email"], "max_amount": "1000", "currency": "usd"},
    }
    # Raising a level needs the autonomy gate met on this workspace's evidence (ADR 0213).
    r = await client.put(url, json=ok, headers=ws.headers())
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "autonomy_gate_not_met"
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    r = await client.put(url, json=ok, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["level"] == "act_then_tell"
    assert body["conditions"] == {
        "channels": ["email"],
        "max_amount": "1000.0000",
        "currency": "USD",
    }
    assert body["version"] == 2
    # Idempotent PUT: no change, no new version.
    assert (await client.put(url, json=ok, headers=ws.headers())).json()["version"] == 2
    listed = (await client.get("/api/v1/automations", headers=ws.headers())).json()
    assert next(a for a in listed if a["key"] == "follow_ups")["level"] == "act_then_tell"

    never = {**ok, "action_type": "send_reminder", "recipient_class": "new_recipient"}
    r = await client.put(url, json=never, headers=ws.headers())
    assert r.status_code == 400
    assert r.json()["details"] == {"reason": "sensitive_recipient"}
    money = {"action_type": "move_money", "recipient_class": "bank", "level": "ask_if_unsure"}
    r = await client.put("/api/v1/automations/purser/policy", json=money, headers=ws.headers())
    assert r.json()["details"] == {"reason": "never_automatic"}
    wrong_job = {**ok, "action_type": "select_freight_quote"}
    assert (await client.put(url, json=wrong_job, headers=ws.headers())).status_code == 400
    assert (
        await client.put("/api/v1/automations/nope/policy", json=ok, headers=ws.headers())
    ).status_code == 422
    half = {**ok, "conditions": {"max_amount": "5"}}
    assert (await client.put(url, json=half, headers=ws.headers())).status_code == 422
    floaty = {**ok, "confidence_threshold": 0.9}
    assert (await client.put(url, json=floaty, headers=ws.headers())).status_code == 422
    allowed_always = {**never, "level": "always_ask"}
    assert (await client.put(url, json=allowed_always, headers=ws.headers())).status_code == 200


@pytest.mark.parametrize("role", [Role.OPS, Role.FINANCE, Role.VIEWER])
async def test_only_owner_and_admin_manage_automations(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    headers = await ws.add_member(role)
    body = {"action_type": "send_reminder", "recipient_class": "supplier", "level": "always_ask"}
    r = await client.put("/api/v1/automations/follow_ups/policy", json=body, headers=headers)
    assert r.status_code == 403
    admin = await ws.add_member(Role.ADMIN)
    r = await client.put("/api/v1/automations/follow_ups/policy", json=body, headers=admin)
    assert r.status_code == 200


async def test_suggestion_appears_after_n_approvals(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "approvals_raise_after", 2)
    for _ in range(2):
        a = await pending(ws, forwarder)
        await client.post(f"{URL}/{a}/approve", json={}, headers=ws.headers())
    listed = (await client.get("/api/v1/automations", headers=ws.headers())).json()
    [policy] = next(a for a in listed if a["key"] == "follow_ups")["policies"]
    assert policy["level"] == "always_ask"
    assert policy["suggestion"]["direction"] == "raise"
    assert policy["suggestion"]["to_level"] == "ask_if_unsure"
    assert "2" in policy["suggestion"]["message"]


# ---------------------------------------------------------------- undo


async def test_undo_endpoint(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder))
    item = str(outcome.outbox_item_id)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(f"/api/v1/outbox/{item}/undo", headers=viewer)).status_code == 403
    assert (
        await client.post(f"/api/v1/outbox/{item}/undo", headers={**ws.headers()})
    ).status_code == 200
    r = await client.post(f"/api/v1/outbox/{item}/undo", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["detail"] == copy.APPROVAL_ERRORS["undo_closed"]
    assert (
        await client.post(f"/api/v1/outbox/{uuid.uuid4()}/undo", headers=ws.headers())
    ).status_code == 404
    a = (await client.get(f"{URL}/{outcome.approval.id}", headers=ws.headers())).json()
    assert a["status"] == "cancelled"
    assert a["status_label"] == "Undone"


async def test_undo_body_shape(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    await set_policy(ws, threshold=Decimal("0.5"))
    outcome = await propose(ws, proposal(forwarder))
    r = await client.post(f"/api/v1/outbox/{outcome.outbox_item_id}/undo", headers=ws.headers())
    body = r.json()
    assert body["outbox_item"]["status"] == "cancelled"
    assert body["approval_status"] == "cancelled"
    assert body["approval_id"] == str(outcome.approval.id)
