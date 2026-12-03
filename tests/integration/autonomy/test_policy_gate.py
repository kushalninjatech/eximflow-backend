"""AC3 (ADR 0213, ADR 0210 §5.1): `PUT /automations/{key}/policy` raises a level above
`always_ask` only when the workspace's evidence meets the gate; 409 `autonomy_gate_not_met` names
what is missing. Lowering is always allowed."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.approval_constants import ActionType, RecipientClass
from tests.integration.approvals.conftest import NOW
from tests.integration.autonomy.evidence import (
    golden_passed,
    insert_decided,
    seed_gate_evidence,
    seed_shadow,
)
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.usefixtures("frozen")

API = "/api/v1/automations"
FOLLOW_UPS = f"{API}/follow_ups/policy"
RAISE = {
    "action_type": "send_reminder",
    "recipient_class": "regular_forwarder",
    "level": "act_then_tell",
}


async def put(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any], url: str = FOLLOW_UPS
) -> httpx.Response:
    return await client.put(url, json=body, headers=ws.headers())


async def policies(client: httpx.AsyncClient, ws: Workspace, key: str) -> list[dict[str, Any]]:
    listed = (await client.get(API, headers=ws.headers())).json()
    found: list[dict[str, Any]] = next(a for a in listed if a["key"] == key)["policies"]
    return found


async def test_ac3_raise_without_evidence_is_409_naming_what_is_missing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await put(client, ws, RAISE)
    assert r.status_code == 409, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["details"]["code"] == "autonomy_gate_not_met"
    assert body["details"]["action_type"] == "send_reminder"
    assert body["details"]["recipient_class"] == "regular_forwarder"
    missing = body["details"]["missing"]
    assert "samples: 0 of 30" in missing
    assert "lower_bound: 0.0000 < 0.95" in missing
    assert "golden_pass5: not run (needs 0.99)" in missing
    assert "agent" not in r.text.lower()
    # Nothing was stored.
    assert await policies(client, ws, "follow_ups") == []


async def test_ac3_partial_evidence_names_the_gap(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    golden_passed(monkeypatch, tmp_path)
    await seed_shadow(ws, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER, n=12)
    r = await put(client, ws, {**RAISE, "recipient_class": "supplier"})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["samples: 12 of 50", "lower_bound: 0.7575 < 0.95"]


async def test_ac3_with_synthetic_evidence_200_and_the_level_is_stored(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    r = await put(client, ws, RAISE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["level"] == "act_then_tell"
    # No cap given: the gate's (ADR 0210 §5.1 row 1: 20 a day).
    assert body["max_auto_per_day"] == 20
    assert body["demoted_at"] is None
    [stored] = await policies(client, ws, "follow_ups")
    assert stored["level"] == "act_then_tell"


async def test_ac3_lowering_is_always_200(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    assert (await put(client, ws, RAISE)).status_code == 200
    # The evidence goes away (the nightly no longer passes): lowering still works, step by step.
    golden_passed(monkeypatch, tmp_path, value=0.5)
    r = await put(client, ws, {**RAISE, "level": "ask_if_unsure"})
    assert r.status_code == 200, r.text
    assert r.json()["level"] == "ask_if_unsure"
    # ...and raising back needs the gate again.
    assert (await put(client, ws, RAISE)).status_code == 409
    r = await put(client, ws, {**RAISE, "level": "always_ask"})
    assert r.status_code == 200, r.text
    assert r.json()["level"] == "always_ask"


async def test_ac3_keeping_the_level_needs_no_new_evidence_but_must_fit_the_gate(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    assert (await put(client, ws, RAISE)).status_code == 200
    golden_passed(monkeypatch, tmp_path, value=0.5)
    narrowed = {**RAISE, "conditions": {"channels": ["email"]}}
    assert (await put(client, ws, narrowed)).status_code == 200
    r = await put(client, ws, {**narrowed, "max_auto_per_day": 21})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["max_auto_per_day: 21 above 20"]


async def test_ac3_a_cap_above_the_gate_is_refused(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    r = await put(client, ws, {**RAISE, "max_auto_per_day": 21})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["max_auto_per_day: 21 above 20"]
    r = await put(client, ws, {**RAISE, "max_auto_per_day": 5})
    assert r.status_code == 200, r.text
    assert r.json()["max_auto_per_day"] == 5
    assert (await put(client, ws, {**RAISE, "max_auto_per_day": 0})).status_code == 422


async def test_ac3_an_ungated_pair_can_never_be_raised(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(
        ws, monkeypatch, tmp_path, ActionType.SEND_MESSAGE, RecipientClass.CUSTOMER
    )
    body = {"action_type": "send_message", "recipient_class": "customer", "level": "ask_if_unsure"}
    r = await put(client, ws, body, f"{API}/smart_inbox/policy")
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["gate: none for this action and recipient class"]
    # always_ask is always storable.
    r = await put(client, ws, {**body, "level": "always_ask"}, f"{API}/smart_inbox/policy")
    assert r.status_code == 200, r.text


async def test_ac3_buyer_updates_are_earned_in_two_steps(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(
        ws,
        monkeypatch,
        tmp_path,
        ActionType.SEND_BUYER_UPDATE,
        RecipientClass.CUSTOMER,
        job="buyer_updates",
    )
    url = f"{API}/live_tracking/policy"
    body = {"action_type": "send_buyer_update", "recipient_class": "customer"}
    r = await put(client, ws, {**body, "level": "act_then_tell"}, url)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["level: act_then_tell only after ask_if_unsure"]
    assert (await put(client, ws, {**body, "level": "ask_if_unsure"}, url)).status_code == 200
    r = await put(client, ws, {**body, "level": "act_then_tell"}, url)
    assert r.status_code == 200, r.text
    assert r.json()["max_auto_per_day"] == 10


async def test_ac3_a_critical_rejection_150_items_ago_blocks(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    start = NOW - timedelta(days=5)
    await insert_decided(ws, count=1, status="rejected", reason_code="wrong_recipient", start=start)
    await insert_decided(ws, count=149, status="approved", start=start + timedelta(minutes=1))
    r = await put(client, ws, RAISE)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["critical_errors: 1 in the last 200"]


async def test_ac3_a_critical_rejection_more_than_200_items_ago_no_longer_blocks(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    start = NOW - timedelta(days=5)
    await insert_decided(ws, count=1, status="rejected", reason_code="wrong_fact", start=start)
    await insert_decided(ws, count=200, status="approved", start=start + timedelta(minutes=1))
    assert (await put(client, ws, RAISE)).status_code == 200


async def test_ac3_a_non_critical_reason_does_not_block(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    await insert_decided(
        ws, count=1, status="rejected", reason_code="not_needed", start=NOW - timedelta(days=1)
    )
    assert (await put(client, ws, RAISE)).status_code == 200


async def test_ac3_a_person_can_reject_with_a_critical_code_that_then_blocks(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tests.integration.approvals.conftest import (
        make_recipient,
        mark_contacted,
        proposal,
        propose,
    )

    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    forwarder = await make_recipient(ws)
    await mark_contacted(ws, forwarder)
    a = (await propose(ws, proposal(forwarder))).approval
    r = await client.post(
        f"/api/v1/approvals/{a.id}/reject",
        json={"reason": "Sent to the wrong person", "reason_code": "wrong_recipient"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["reject_reason_code"] == "wrong_recipient"
    r = await put(client, ws, RAISE)
    assert r.status_code == 409
    assert "critical_errors: 1 in the last 200" in r.json()["details"]["missing"]


async def test_ac3_only_owners_and_admins_raise(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.constants import Role

    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    ops = await ws.add_member(Role.OPS)
    assert (await client.put(FOLLOW_UPS, json=RAISE, headers=ops)).status_code == 403


async def test_ac3_no_write_stores_a_cap_above_the_gate_lowering_included(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    assert (await put(client, ws, RAISE)).status_code == 200
    lower = {**RAISE, "level": "ask_if_unsure"}
    r = await put(client, ws, {**lower, "max_auto_per_day": 500})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["max_auto_per_day: 500 above 20"]
    r = await put(client, ws, {**lower, "max_auto_per_day": 10})
    assert r.status_code == 200, r.text
    assert r.json()["max_auto_per_day"] == 10
    ask = {**RAISE, "level": "always_ask"}
    r = await put(client, ws, {**ask, "max_auto_per_day": 21})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["max_auto_per_day: 21 above 20"]
    r = await put(client, ws, ask)
    assert r.status_code == 200, r.text
    assert (r.json()["level"], r.json()["max_auto_per_day"]) == ("always_ask", 10)


async def test_ac3_a_pair_with_no_gate_takes_no_cap(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = {
        "action_type": "send_message",
        "recipient_class": "customer",
        "level": "always_ask",
        "max_auto_per_day": 5,
    }
    r = await put(client, ws, body, f"{API}/smart_inbox/policy")
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["max_auto_per_day: 5 above 0"]


async def test_ac3_another_automations_shadow_evidence_never_counts(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Follow-ups' shadow comparisons of reminders to forwarders: Purser proposes the same
    # (action, class) but may not borrow them.
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    r = await put(client, ws, RAISE, f"{API}/purser/policy")
    assert r.status_code == 409, r.text
    assert "samples: 0 of 30" in r.json()["details"]["missing"]
    # Comparisons recorded by another job don't count for follow-ups either.
    await seed_shadow(ws, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER, job="buyer_updates")
    r = await put(client, ws, {**RAISE, "recipient_class": "supplier"})
    assert r.status_code == 409, r.text
    assert "samples: 0 of 50" in r.json()["details"]["missing"]
    assert (await put(client, ws, RAISE)).status_code == 200
