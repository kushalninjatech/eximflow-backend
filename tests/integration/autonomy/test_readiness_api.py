"""AC4, AC7, AC8 (ADR 0213, ADR 0210 §5.4): `GET /automations/{key}/readiness` shows, per action x
recipient class, the level, the gate and this workspace's evidence of the last 90 days; another
tenant's evidence never counts; with AI off people still decide and readiness calls no model."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core.approval_constants import (
    AUTOMATION_ACTIONS,
    ActionType,
    AutomationKey,
    RecipientClass,
)
from app.core.constants import ActorType
from app.core.stats import rate
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from tests.integration.approvals.conftest import (
    NOW,
    Recipient,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
)
from tests.integration.autonomy.evidence import (
    golden_passed,
    insert_decided,
    seed_gate_evidence,
    seed_shadow,
)
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.usefixtures("frozen")

API = "/api/v1/automations"
APPROVALS = "/api/v1/approvals"
FWD = ("send_reminder", "regular_forwarder")


def d4(value: float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


async def readiness(client: httpx.AsyncClient, ws: Workspace, key: str = "follow_ups") -> Any:
    r = await client.get(f"{API}/{key}/readiness", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


def row(body: Any, action: str, cls: str) -> dict[str, Any]:
    found: dict[str, Any] = next(
        x for x in body["rows"] if (x["action_type"], x["recipient_class"]) == (action, cls)
    )
    return found


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


async def test_ac4_one_row_per_action_and_recipient_class(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = await readiness(client, ws)
    assert body["automation"] == "follow_ups"
    assert body["as_of"].startswith(NOW.isoformat().replace("+00:00", ""))
    pairs = [(x["action_type"], x["recipient_class"]) for x in body["rows"]]
    expected = [
        (a.value, c.value)
        for a in sorted(AUTOMATION_ACTIONS[AutomationKey.FOLLOW_UPS])
        for c in RecipientClass
    ]
    assert pairs == expected
    gate = row(body, *FWD)["gate"]
    assert gate == {
        "order": 1,
        "maxLevel": "act_then_tell",
        "minSamples": 30,
        "minLowerBound": "0.9500",
        "minGolden": "0.9900",
        "capPerDay": 20,
    }
    # Ungated pairs say so: they can never be raised.
    assert row(body, "send_message", "regular_forwarder")["gate"] is None
    assert row(body, "send_reminder", "customer")["gate"] is None
    assert all(x["level"] == "always_ask" for x in body["rows"])
    assert "agent" not in str(body).lower()


async def test_ac4_no_evidence_at_all_is_zeros_and_nulls(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = row(await readiness(client, ws), *FWD)
    assert r["evidence"] == {
        "samples": 0,
        "lower_bound": None,
        "critical_errors": 0,
        "last_critical_at": None,
        "golden_pass5": None,
    }
    empty = {"value": None, "n": 0, "lower": None, "upper": None}
    for key in ("approve_as_is", "edit_rate", "reject_rate", "shadow_agreement"):
        assert r[key] == empty
    assert r["volume_30d"] == 0
    assert r["rejects_by_reason"] == {}
    assert r["undo_count"] == 0
    assert r["examples"] == []
    # Never invented: no data means null.
    for key in ("coverage", "median_minutes_ai", "median_minutes_person", "cost_per_item_usd"):
        assert r[key] is None


async def test_ac4_evidence_from_shadow_matches_and_approvals(
    client: httpx.AsyncClient,
    ws: Workspace,
    forwarder: Recipient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    golden_passed(monkeypatch, tmp_path, value=0.995)
    await seed_shadow(
        ws, ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER, n=12, matches=11
    )
    ids = [str((await propose(ws, proposal(forwarder))).approval.id) for _ in range(4)]
    for approval_id in ids[:2]:
        r = await client.post(f"{APPROVALS}/{approval_id}/approve", json={}, headers=ws.headers())
        assert r.status_code == 200, r.text
    r = await client.post(
        f"{APPROVALS}/{ids[2]}/approve",
        json={"edits": {"body": "Hi Ravi, the SI draft please, today."}},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"{APPROVALS}/{ids[3]}/reject",
        json={"reason": "Already chased by phone", "reason_code": "not_needed"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text

    x = row(await readiness(client, ws), *FWD)
    # 12 shadow comparisons (11 matches) + 4 human decisions (2 approved as is).
    combined = rate(11 + 2, 12 + 4)
    assert x["evidence"] == {
        "samples": 16,
        "lower_bound": d4(combined.lower),
        "critical_errors": 0,
        "last_critical_at": None,
        "golden_pass5": "0.9950",
    }
    as_is = rate(2, 4)
    assert x["approve_as_is"] == {
        "value": "0.5000",
        "n": 4,
        "lower": d4(as_is.lower),
        "upper": d4(as_is.upper),
    }
    assert x["edit_rate"]["value"] == "0.2500"
    assert x["reject_rate"]["value"] == "0.2500"
    shadow = rate(11, 12)
    assert x["shadow_agreement"] == {
        "value": d4(shadow.value or 0),
        "n": 12,
        "lower": d4(shadow.lower),
        "upper": d4(shadow.upper),
    }
    assert x["rejects_by_reason"] == {"not_needed": 1}
    assert x["volume_30d"] == 4
    assert len(x["examples"]) == 4
    assert {e["outcome"] for e in x["examples"]} == {"approved", "edited", "rejected"}
    assert {e["approval_id"] for e in x["examples"]} == set(ids)
    assert all(e["id"] == e["approval_id"] for e in x["examples"])
    # Another class of the same action saw nothing.
    assert row(await readiness(client, ws), "send_reminder", "supplier")["evidence"]["samples"] == 0


async def test_ac4_at_most_five_examples_newest_first(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await insert_decided(ws, count=8, status="approved", start=NOW - timedelta(hours=2))
    examples = row(await readiness(client, ws), *FWD)["examples"]
    assert len(examples) == 5
    assert [e["summary"] for e in examples] == [f"Synthetic reminder {i}" for i in (7, 6, 5, 4, 3)]


async def test_ac4_critical_errors_and_the_last_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    at = NOW - timedelta(days=3)
    await insert_decided(ws, count=1, status="rejected", reason_code="wrong_fact", start=at)
    await insert_decided(ws, count=3, status="approved", start=at + timedelta(hours=1))
    x = row(await readiness(client, ws), *FWD)
    assert x["evidence"]["critical_errors"] == 1
    assert x["evidence"]["last_critical_at"].startswith("2026-11-28")
    assert x["rejects_by_reason"] == {"wrong_fact": 1}


async def test_ac4_evidence_older_than_90_days_is_ignored(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = NOW - timedelta(days=91)
    await seed_shadow(
        ws, ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER, n=50, day=old.date()
    )
    await insert_decided(ws, count=3, status="approved", start=old)
    x = row(await readiness(client, ws), *FWD)
    assert x["evidence"]["samples"] == 0
    assert x["approve_as_is"]["n"] == 0


async def test_ac4_level_comes_from_the_policy(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)
    r = await client.put(
        f"{API}/follow_ups/policy",
        json={
            "action_type": "send_reminder",
            "recipient_class": "regular_forwarder",
            "level": "ask_if_unsure",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    body = await readiness(client, ws)
    assert row(body, *FWD)["level"] == "ask_if_unsure"
    assert row(body, *FWD)["evidence"]["golden_pass5"] == "1.0000"
    assert row(body, "send_reminder", "supplier")["level"] == "always_ask"


async def test_ac4_unknown_automation_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{API}/nope/readiness", headers=ws.headers())
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_ac4_needs_sign_in(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"{API}/follow_ups/readiness")).status_code == 401


async def test_ac4_every_automation_has_a_readiness(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for key in AutomationKey:
        body = await readiness(client, ws, key.value)
        assert len(body["rows"]) == len(AUTOMATION_ACTIONS[key]) * len(RecipientClass)


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # The other workspace has every piece of evidence; this one has none of its own.
    await seed_gate_evidence(other_ws, monkeypatch, tmp_path)
    await insert_decided(
        other_ws, count=1, status="rejected", reason_code="wrong_record", start=NOW
    )
    mine = row(await readiness(client, ws), *FWD)
    assert mine["evidence"]["samples"] == 0
    assert mine["evidence"]["critical_errors"] == 0
    assert mine["examples"] == []
    theirs = row(await readiness(client, other_ws), *FWD)
    assert theirs["evidence"]["samples"] == 201
    assert theirs["evidence"]["critical_errors"] == 1
    # A raise here is judged on this workspace's evidence only.
    body = {
        "action_type": "send_reminder",
        "recipient_class": "regular_forwarder",
        "level": "ask_if_unsure",
    }
    r = await client.put(f"{API}/follow_ups/policy", json=body, headers=ws.headers())
    assert r.status_code == 409, r.text
    assert "samples: 0 of 30" in r.json()["details"]["missing"]
    # ...and the other workspace's critical errors block it, not this one.
    r = await client.put(f"{API}/follow_ups/policy", json=body, headers=other_ws.headers())
    assert r.status_code == 409, r.text
    assert r.json()["details"]["missing"] == ["critical_errors: 1 in the last 200"]
    await seed_shadow(ws, ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER)
    r = await client.put(f"{API}/follow_ups/policy", json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    others = (await client.get(API, headers=other_ws.headers())).json()
    assert next(a for a in others if a["key"] == "follow_ups")["policies"] == []


async def ai_runs(ws: Workspace) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(AIRun))).scalar_one())


async def test_ac8_ai_off_people_decide(
    client: httpx.AsyncClient, ws: Workspace, forwarder: Recipient
) -> None:
    pending = [str((await propose(ws, proposal(forwarder))).approval.id) for _ in range(2)]
    off = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert off.status_code == 200, off.text
    before = await ai_runs(ws)
    # People approve and reject as before; a reason code is optional for them.
    r = await client.post(f"{APPROVALS}/{pending[0]}/approve", json={}, headers=ws.headers())
    assert r.status_code == 200, r.text
    r = await client.post(
        f"{APPROVALS}/{pending[1]}/reject", json={"reason": "Not now"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    assert r.json()["reject_reason_code"] is None
    # Readiness reads evidence only: it answers with AI off and calls no model.
    x = row(await readiness(client, ws), *FWD)
    assert x["approve_as_is"]["n"] == 2
    assert x["rejects_by_reason"] == {}
    assert await ai_runs(ws) == before


async def test_ac4_shadow_evidence_belongs_to_the_automations_own_jobs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await seed_shadow(
        ws, ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER, job="follow_ups"
    )
    assert row(await readiness(client, ws), *FWD)["shadow_agreement"]["n"] == 200
    # Purser proposes the same action to the same class: it sees none of follow-ups' evidence.
    purser = row(await readiness(client, ws, "purser"), *FWD)
    assert purser["shadow_agreement"]["n"] == 0
    assert purser["evidence"]["samples"] == 0


async def test_ac4_readiness_costs_the_same_queries_whatever_the_number_of_rows(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    counted: list[str] = []

    def count(*args: Any) -> None:
        counted.append(str(args[2]))

    async def statements(key: str) -> int:
        counted.clear()
        event.listen(Engine, "before_cursor_execute", count)
        try:
            await readiness(client, ws, key)
        finally:
            event.remove(Engine, "before_cursor_execute", count)
        return len(counted)

    await insert_decided(ws, count=3, status="approved", start=NOW - timedelta(hours=1))
    # Both have shadow jobs, so both read them: 7 rows against 21, the same statements.
    few = await statements("smart_inbox")  # 1 action x 7 classes
    many = await statements("collections")  # 3 actions x 7 classes
    assert few == many
    assert few <= 20
    # Purser has no shadow job of its own: 126 rows, and two fewer statements, not more.
    assert await statements("purser") == few - 2
