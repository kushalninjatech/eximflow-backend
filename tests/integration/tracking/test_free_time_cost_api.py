"""Origin detention clock and per-diem cost on GET /shipments/{id}/tracking (ADR 0355)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from app.core import clock
from app.core.tracking_constants import EmptyIndicator, LocationRole
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.tracking.free_time import end_of_day
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import system_ctx
from tests.integration.tracking.api_support import (
    CONTAINER,
    URL,
    booked_shipment,
    party,
    quote_body,
)
from tests.integration.tracking.support import activate, event, ingest, registry, rows

PICKED = datetime(2031, 5, 1, 6, 0, tzinfo=UTC)
ORIG, D = LocationRole.ORIGIN, LocationRole.DESTINATION
EMPTY, LADEN = EmptyIndicator.EMPTY, EmptyIndicator.LADEN


async def tracked(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    booking_free_days: int | None = None,
    quote_free_days: int | None = 5,
    per_diem: dict[str, str] | None = None,
    select_quote: bool = True,
) -> tuple[dict[str, Any], uuid.UUID]:
    s = await booked_shipment(client, ws)
    sub = (
        await client.post(
            f"{URL}/{s['id']}/tracking/subscriptions",
            json={"ref_type": "container", "ref_value": CONTAINER},
            headers=ws.headers(),
        )
    ).json()
    sid = uuid.UUID(sub["id"])
    await activate(ws, sid)
    if booking_free_days is not None:
        await rows(
            ws,
            "UPDATE bookings SET free_days_origin = :n WHERE shipment_id = :id RETURNING id",
            n=booking_free_days,
            id=uuid.UUID(s["id"]),
        )
    provider = await party(client, ws, "Synthetic Forwarder", "freight_forwarder")
    body = quote_body(provider, shipment_id=s["id"], free_days_origin=quote_free_days)
    if per_diem:
        body["per_diem"] = per_diem
    r = await client.post("/api/v1/freight-quotes", json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    if select_quote:
        await rows(
            ws,
            "UPDATE freight_quotes SET status = 'selected' WHERE id = :id RETURNING id",
            id=uuid.UUID(r.json()["id"]),
        )
    return s, sid


async def view(client: httpx.AsyncClient, ws: Workspace, s: dict[str, Any], at: datetime) -> Any:
    with clock.frozen_at(at):
        r = await client.get(f"{URL}/{s['id']}/tracking", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


def origin(body: Any) -> dict[str, Any]:
    (clk,) = [c for c in body["free_time"] if c["kind"] == "origin_detention"]
    assert isinstance(clk, dict)
    return clk


async def pick_up(ws: Workspace, sid: uuid.UUID) -> None:
    await ingest(
        ws, sid, [event("PICK", PICKED, role=ORIG, empty=EMPTY)], at=PICKED, reg=registry()
    )


async def test_ac1_origin_clock_running(client: httpx.AsyncClient, ws: Workspace) -> None:
    s, sid = await tracked(client, ws, per_diem={"amount": "75.00", "currency": "USD"})
    await pick_up(ws, sid)
    body = await view(client, ws, s, PICKED + timedelta(days=2))
    clk = origin(body)
    assert clk["last_free_day"] == "2031-05-05"
    assert clk["running"] is True
    assert clk["days_left"] == 2
    assert clk["free_days"] == 5
    assert clk["days_over"] == 0
    assert clk["per_diem"] == {"amount": "75.0000", "currency": "USD"}
    assert clk["cost_so_far"] == {"amount": "0.0000", "currency": "USD"}
    assert body["free_time_ends"]["kind"] == "origin_detention"


async def test_booking_free_days_win_over_the_quote(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s, sid = await tracked(client, ws, booking_free_days=3, quote_free_days=9)
    await pick_up(ws, sid)
    assert origin(await view(client, ws, s, PICKED))["last_free_day"] == "2031-05-03"


async def test_ac2_gate_in_stops_and_destination_unchanged(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s, sid = await tracked(client, ws)
    gated = PICKED + timedelta(days=2)
    arrived = PICKED + timedelta(days=30)
    await ingest(
        ws,
        sid,
        [
            event("PICK", PICKED, role=ORIG, empty=EMPTY),
            event("GTIN", gated, role=ORIG, empty=LADEN),
            event("DISC", arrived, role=D),
        ],
        at=arrived,
        reg=registry(),
    )
    body = await view(client, ws, s, arrived + timedelta(days=1))
    clk = origin(body)
    assert clk["running"] is False
    assert clk["stopped_at"] is not None
    kinds = [c["kind"] for c in body["free_time"]]
    assert kinds == ["combined", "origin_detention"]
    combined = body["free_time"][0]
    assert combined["last_free_day"] == (arrived.date() + timedelta(days=4)).isoformat()
    assert combined["running"] is True
    assert body["free_time_ends"]["kind"] == "combined"


async def test_ac2_destination_unchanged_when_the_gate_in_is_never_reported(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s, sid = await tracked(client, ws, per_diem={"amount": "75.00", "currency": "USD"})
    loaded = PICKED + timedelta(days=3)
    arrived = PICKED + timedelta(days=30)
    await ingest(
        ws,
        sid,
        [
            event("PICK", PICKED, role=ORIG, empty=EMPTY),
            event("LOAD", loaded, role=ORIG),
            event("DEPA", loaded + timedelta(days=1), role=ORIG),
            event("DISC", arrived, role=D),
        ],
        at=arrived,
        reg=registry(),
    )
    body = await view(client, ws, s, arrived + timedelta(days=1))
    clk = origin(body)
    assert clk["running"] is False
    assert clk["days_over"] == 0
    assert body["free_time_ends"]["kind"] == "combined"
    timers = await rows(
        ws,
        "SELECT dedupe_key FROM timers WHERE subject_id = :id AND kind = 'tracking.free_time'",
        id=uuid.UUID(s["id"]),
    )
    assert timers
    assert all(":combined:" in t[0] for t in timers)


async def test_cost_total_sums_more_than_one_clock(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s, sid = await tracked(client, ws, per_diem={"amount": "75.00", "currency": "USD"})
    arrived = PICKED + timedelta(days=10)
    await ingest(
        ws,
        sid,
        [event("PICK", PICKED, role=ORIG, empty=EMPTY), event("DISC", arrived, role=D)],
        at=arrived,
        reg=registry(),
    )
    # Origin: still running, last free day May 5. Combined: 5 days from the discharge day.
    body = await view(client, ws, s, arrived + timedelta(days=7))
    costs = [c["cost_so_far"] for c in body["free_time"]]
    assert all(c is not None for c in costs)
    assert len(costs) == 2
    expected = sum(float(c["amount"]) for c in costs)
    assert float(body["free_time_cost_total"]["amount"]) == expected
    assert expected > float(origin(body)["cost_so_far"]["amount"])


async def test_ac3_cost_so_far_and_total(client: httpx.AsyncClient, ws: Workspace) -> None:
    s, sid = await tracked(client, ws, per_diem={"amount": "75.00", "currency": "USD"})
    await pick_up(ws, sid)
    body = await view(client, ws, s, PICKED + timedelta(days=7))  # last free day May 5 + 3
    clk = origin(body)
    assert clk["days_over"] == 3
    assert clk["per_diem"] == {"amount": "75.0000", "currency": "USD"}
    assert clk["cost_so_far"] == {"amount": "225.0000", "currency": "USD"}
    assert body["free_time_cost_total"] == {"amount": "225.0000", "currency": "USD"}


async def test_ac4_unknowns_are_null(client: httpx.AsyncClient, ws: Workspace) -> None:
    s, sid = await tracked(client, ws)  # selected quote has free days but no per-diem
    await pick_up(ws, sid)
    body = await view(client, ws, s, PICKED + timedelta(days=7))
    clk = origin(body)
    assert clk["days_over"] == 3
    assert clk["per_diem"] is None
    assert clk["cost_so_far"] is None
    assert body["free_time_cost_total"] is None

    # A quote that was never selected supplies neither free days nor per-diem.
    s2, sid2 = await tracked(
        client, ws, per_diem={"amount": "75", "currency": "USD"}, select_quote=False
    )
    await pick_up(ws, sid2)
    body2 = await view(client, ws, s2, PICKED + timedelta(days=7))
    assert [c for c in body2["free_time"] if c["kind"] == "origin_detention"] == []
    assert body2["free_time_cost_total"] is None


async def test_ac5_origin_alert_timer(client: httpx.AsyncClient, ws: Workspace) -> None:
    s, sid = await tracked(client, ws)
    await pick_up(ws, sid)
    expires = end_of_day(date(2031, 5, 5))
    sql = (
        "SELECT due_at, status, dedupe_key FROM timers"
        " WHERE subject_id = :id AND kind = 'tracking.free_time' ORDER BY due_at"
    )
    timers = await rows(ws, sql, id=uuid.UUID(s["id"]))
    assert [(t[0], t[1]) for t in timers] == [
        (expires - timedelta(hours=48), "pending"),
        (expires - timedelta(hours=24), "pending"),
        (expires, "pending"),
    ]
    assert all(f":origin_detention:{CONTAINER}:" in t[2] for t in timers)

    # Replaying the stream schedules nothing new.
    await pick_up(ws, sid)
    assert len(await rows(ws, sql, id=uuid.UUID(s["id"]))) == 3

    at48 = expires - timedelta(hours=48)
    with clock.frozen_at(at48):
        report = await TimerDispatchService(ws.sessions).fire_due(system_ctx(ws), now=at48)
    assert report.failed == 0
    states = await rows(ws, sql, id=uuid.UUID(s["id"]))
    assert states[0][1] != "pending"
    assert [t[1] for t in states[1:]] == ["pending", "pending"]
    alerts = await rows(
        ws,
        "SELECT title FROM tasks WHERE subject_id = :id AND title ILIKE '%free time at origin ends%'",
        id=uuid.UUID(s["id"]),
    )
    assert alerts

    # The laden gate-in stops the clock and cancels what is left.
    gated = PICKED + timedelta(days=2)
    await ingest(ws, sid, [event("GTIN", gated, role=ORIG, empty=LADEN)], at=gated, reg=registry())
    pending = await rows(
        ws,
        "SELECT count(*) FROM timers WHERE subject_id = :id"
        " AND kind = 'tracking.free_time' AND status = 'pending'",
        id=uuid.UUID(s["id"]),
    )
    assert pending[0][0] == 0


async def test_ac6_tenant(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    s, sid = await tracked(client, ws, per_diem={"amount": "75.00", "currency": "USD"})
    await pick_up(ws, sid)
    r = await client.get(f"{URL}/{s['id']}/tracking", headers=other_ws.headers())
    assert r.status_code == 404
