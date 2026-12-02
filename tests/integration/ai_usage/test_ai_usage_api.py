"""AI usage API (screen AI-14, ADR 0214): zeros for a new workspace, permissions, the behaviour
choice (audited), the CSV export, tenant isolation and the paused reason in `/ai/features`."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

import httpx

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.constants import Role
from tests.integration.ai_usage.support import at, new_key, record, set_allowance, sql
from tests.integration.conftest import Workspace

USAGE = "/api/v1/ai/usage"


def meter(body: dict[str, object], key: str) -> dict[str, object]:
    meters = body["meters"]
    assert isinstance(meters, list)
    return next(m for m in meters if m["meter"] == key)


async def test_a_new_workspace_reads_zero_on_every_meter(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(USAGE, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["current"] is True
    assert len(body["meters"]) == len(Meter)
    for m in body["meters"]:
        assert Decimal(m["used"]) == 0
        assert m["included"] is None
        assert m["status"] == "no_allowance"
        assert m["behaviour"] == "pause"
        assert m["paused"] is False
        assert m["events"] == 0
        assert "agent" not in (m["name"] + m["description"]).lower()
    assert body["paused_features"] == []
    assert body["period_start"] < body["period_end"]


async def test_only_owners_and_admins_see_and_change_usage(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for role in (Role.VIEWER, Role.OPS, Role.FINANCE, Role.SALES):
        h = await ws.add_member(role)
        assert (await client.get(USAGE, headers=h)).status_code == 403, role
        assert (await client.get(f"{USAGE}/export", headers=h)).status_code == 403, role
        r = await client.put(
            f"{USAGE}/allowances/document_pages_read", json={"behaviour": "continue"}, headers=h
        )
        assert r.status_code == 403, role
    admin = await ws.add_member(Role.ADMIN)
    assert (await client.get(USAGE, headers=admin)).status_code == 200
    assert (await client.get(USAGE)).status_code == 401


async def test_usage_against_an_allowance(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_allowance(ws, Meter.DOCUMENT_PAGES_READ, 10)
    await record(ws, Meter.DOCUMENT_PAGES_READ, 9, new_key(Meter.DOCUMENT_PAGES_READ))
    body = (await client.get(USAGE, headers=ws.headers())).json()
    pages = meter(body, "document_pages_read")
    assert Decimal(str(pages["used"])) == 9
    assert Decimal(str(pages["included"])) == 10
    assert Decimal(str(pages["remaining"])) == 1
    assert pages["percent_used"] == 90
    assert pages["status"] == "warning"
    assert pages["paused"] is False
    await record(ws, Meter.DOCUMENT_PAGES_READ, 2, new_key(Meter.DOCUMENT_PAGES_READ))
    body = (await client.get(USAGE, headers=ws.headers())).json()
    pages = meter(body, "document_pages_read")
    assert pages["status"] == "exhausted"
    assert pages["paused"] is True
    assert Decimal(str(pages["remaining"])) == 0
    assert Decimal(str(pages["overage"])) == 1
    assert body["paused_features"] == ["document_reading"]
    # Shown in the AI switches too, with the reason; manual entry stays the way.
    features = (await client.get("/api/v1/ai/features", headers=ws.headers())).json()
    reading = next(f for f in features["features"] if f["key"] == "document_reading")
    assert reading["enabled"] is False
    assert reading["reason"] == "allowance_exhausted"
    assert reading["reason_label"] == "Paused: this month's AI allowance is used up."
    assert reading["workspace_enabled"] is True
    other = next(f for f in features["features"] if f["key"] == "smart_inbox")
    assert other["enabled"] is True


async def test_choosing_continue_unpauses_and_is_audited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 1)
    await record(ws, Meter.ASSISTANT_QUESTIONS, 1, new_key(Meter.ASSISTANT_QUESTIONS))
    r = await client.post("/api/v1/purser/conversations", json={}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["reason"] == "allowance_exhausted"
    assert "paused until next month" in r.json()["detail"]

    r = await client.put(
        f"{USAGE}/allowances/assistant_questions",
        json={"behaviour": "continue"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert meter(r.json(), "assistant_questions")["paused"] is False
    assert meter(r.json(), "assistant_questions")["behaviour"] == "continue"
    r = await client.post("/api/v1/purser/conversations", json={}, headers=ws.headers())
    assert r.status_code == 201

    audit = await sql(
        ws,
        "SELECT summary, changes FROM audit_log WHERE subject_type = 'ai_usage_allowance'"
        " AND action = 'update' ORDER BY created_at",
    )
    assert audit[-1][1] == {"behaviour": {"from": "pause", "to": "continue"}}
    assert "Questions answered by Purser" in audit[-1][0]
    changed = await sql(
        ws, "SELECT payload FROM domain_events WHERE type = 'ai_usage.allowance_changed'"
    )
    assert changed[0][0]["behaviour"] == "continue"
    # Setting the same value again changes nothing and writes nothing.
    r = await client.put(
        f"{USAGE}/allowances/assistant_questions",
        json={"behaviour": "continue"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert (
        len(await sql(ws, "SELECT 1 FROM domain_events WHERE type = 'ai_usage.allowance_changed'"))
        == 1
    )


async def test_behaviour_without_a_plan_allowance_is_kept_for_later(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.put(
        f"{USAGE}/allowances/tracked_containers",
        json={"behaviour": "continue"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    containers = meter(r.json(), "tracked_containers")
    assert containers["included"] is None
    assert containers["behaviour"] == "continue"
    assert containers["status"] == "no_allowance"


async def test_bad_input_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    r = await client.put(f"{USAGE}/allowances/coffee_cups", json={"behaviour": "pause"}, headers=h)
    assert r.status_code == 404
    assert r.json()["details"]["code"] == "ai_usage_meter_unknown"
    r = await client.put(
        f"{USAGE}/allowances/ai_drafts", json={"behaviour": "unlimited"}, headers=h
    )
    assert r.status_code == 422
    r = await client.put(
        f"{USAGE}/allowances/ai_drafts", json={"behaviour": "pause", "included": 5}, headers=h
    )
    assert r.status_code == 422  # the workspace never sets its own allowance
    assert (await client.get(f"{USAGE}?period=2027-1", headers=h)).status_code == 422
    r = await client.get(f"{USAGE}?period=2027-13", headers=h)
    assert r.status_code == 400
    assert r.json()["details"]["code"] == "ai_usage_bad_period"
    assert (await client.get(f"{USAGE}/export?meter=coffee", headers=h)).status_code == 404


async def test_a_used_up_past_month_is_not_paused(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_allowance(ws, Meter.MESSAGES_ANALYSED, 1)
    await record(
        ws,
        Meter.MESSAGES_ANALYSED,
        2,
        new_key(Meter.MESSAGES_ANALYSED),
        occurred_at=at(2026, 1, 15),
    )
    body = (await client.get(f"{USAGE}?period=2026-01", headers=ws.headers())).json()
    assert body["current"] is False
    assert body["period"] == "2026-01"
    assert meter(body, "messages_analysed")["status"] == "exhausted"
    assert meter(body, "messages_analysed")["paused"] is False
    now = (await client.get(USAGE, headers=ws.headers())).json()
    assert meter(now, "messages_analysed")["status"] == "within"
    assert now["paused_features"] == []


async def test_export_is_csv_of_this_workspaces_rows(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await record(ws, Meter.MESSAGES_ANALYSED, 1, new_key(Meter.MESSAGES_ANALYSED))
    await record(ws, Meter.DOCUMENT_PAGES_READ, 3, new_key(Meter.DOCUMENT_PAGES_READ))
    await record(other_ws, Meter.MESSAGES_ANALYSED, 1, new_key(Meter.MESSAGES_ANALYSED))
    r = await client.get(f"{USAGE}/export", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment;" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert sorted(x["meter"] for x in rows) == ["document_pages_read", "messages_analysed"]
    pages = next(x for x in rows if x["meter"] == "document_pages_read")
    assert (pages["quantity"], pages["unit"], pages["overage_quantity"]) == ("3", "page", "0")
    assert next(x for x in rows if x["meter"] == "messages_analysed")["period"] == (
        mine.period.strftime("%Y-%m")
    )
    only = await client.get(f"{USAGE}/export?meter=document_pages_read", headers=ws.headers())
    assert [x["meter"] for x in csv.DictReader(io.StringIO(only.text))] == ["document_pages_read"]
    assert "document_pages_read.csv" in only.headers["content-disposition"]
    theirs = await client.get(f"{USAGE}/export", headers=other_ws.headers())
    assert len(list(csv.DictReader(io.StringIO(theirs.text)))) == 1


async def test_other_workspaces_usage_and_allowances_are_invisible(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await set_allowance(ws, Meter.DOCUMENT_PAGES_READ, 1, AllowanceBehaviour.PAUSE)
    await record(ws, Meter.DOCUMENT_PAGES_READ, 5, new_key(Meter.DOCUMENT_PAGES_READ))
    body = (await client.get(USAGE, headers=other_ws.headers())).json()
    pages = meter(body, "document_pages_read")
    assert Decimal(str(pages["used"])) == 0
    assert pages["included"] is None
    assert body["paused_features"] == []
    features = (await client.get("/api/v1/ai/features", headers=other_ws.headers())).json()
    reading = next(f for f in features["features"] if f["key"] == "document_reading")
    assert reading["enabled"] is True
