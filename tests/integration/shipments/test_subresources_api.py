"""Lines, bookings and cut-offs, containers and contents, milestones and tasks through the API.
Every write goes through the coordinator: each bumps the shipment version by one."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    TASKS,
    URL,
    add_booking,
    add_line,
    iso,
    make_party,
    make_shipment,
    milestone,
    task_body,
)


async def version_of(client: httpx.AsyncClient, ws: Workspace, sid: str) -> int:
    return int((await client.get(f"{URL}/{sid}", headers=ws.headers())).json()["version"])


# ---------------------------------------------------------------- lines


async def test_lines_numbering_value_and_etag(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await client.post(
        f"{URL}/{sid}/lines",
        json={
            "description": "Cotton yarn",
            "quantity": "1500.5",
            "quantity_unit": "kgm",
            "value_amount": "100",
            "value_currency": "usd",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["line_no"] == 1
    assert first["quantity"] == "1500.5000"
    assert first["quantity_unit"] == "KGM"
    assert r.headers["etag"] == 'W/"2"'
    second = await add_line(client, ws, sid, value_amount="50.5", value_currency="USD")
    assert second["line_no"] == 2
    shipment = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert shipment["value_amount"] == "150.5000"
    assert shipment["value_currency"] == "USD"
    assert shipment["version"] == 3
    lines = (await client.get(f"{URL}/{sid}/lines", headers=ws.headers())).json()
    assert [x["line_no"] for x in lines] == [1, 2]


async def test_line_currency_must_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    await add_line(client, ws, s["id"], value_currency="USD")
    r = await client.post(
        f"{URL}/{s['id']}/lines",
        json={
            "description": "x",
            "quantity": "1",
            "quantity_unit": "KGM",
            "value_amount": "1",
            "value_currency": "EUR",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "currency_mismatch", "currency": "USD"}


async def test_line_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    url = f"{URL}/{s['id']}/lines"
    bad: list[dict[str, Any]] = [
        {"description": "x", "quantity": 1.5, "quantity_unit": "KGM"},  # float
        {"description": "x", "quantity": "0", "quantity_unit": "KGM"},
        {"description": "x", "quantity": "1"},  # no unit
        {"description": "x", "quantity": "1", "quantity_unit": "KGM", "net_weight": "5"},
        {
            "description": "x",
            "quantity": "1",
            "quantity_unit": "KGM",
            "net_weight": "5",
            "gross_weight": "4",
            "weight_unit": "KGM",
        },
        {"description": "x", "quantity": "1", "quantity_unit": "KGM", "value_amount": "5"},
        {"description": "x", "quantity": "1", "quantity_unit": "KGM", "volume": "2"},
        {"description": "x", "quantity": "1", "quantity_unit": "KGM", "hs_code": "39AB"},
    ]
    for body in bad:
        r = await client.post(url, json=body, headers=ws.headers())
        assert r.status_code == 422, body
    r = await client.post(
        url,
        json={
            "description": "x",
            "quantity": "1",
            "quantity_unit": "KGM",
            "product_id": "01936f1e-0000-7000-8000-000000000000",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 400


async def test_update_and_remove_line(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    line = await add_line(client, ws, sid, value_amount="10", value_currency="USD")
    r = await client.patch(
        f"{URL}/{sid}/lines/{line['id']}",
        json={"value_amount": "12.5"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["value_amount"] == "12.5000"
    assert (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()["value_amount"] == (
        "12.5000"
    )
    r = await client.patch(
        f"{URL}/{sid}/lines/{line['id']}", json={"quantity": None}, headers=ws.headers()
    )
    assert r.status_code == 422
    r = await client.delete(f"{URL}/{sid}/lines/{line['id']}", headers=ws.headers())
    assert r.status_code == 204
    assert r.headers["etag"] == f'W/"{await version_of(client, ws, sid)}"'
    after = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert after["lines"] == []
    assert after["value_amount"] is None
    r = await client.delete(f"{URL}/{sid}/lines/{line['id']}", headers=ws.headers())
    assert r.status_code == 404


async def test_sub_resource_if_match_is_checked_when_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    url = f"{URL}/{s['id']}/lines"
    body = {"description": "x", "quantity": "1", "quantity_unit": "KGM"}
    r = await client.post(url, json=body, headers={**ws.headers(), "If-Match": 'W/"5"'})
    assert r.status_code == 412
    r = await client.post(url, json=body, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 201


# ---------------------------------------------------------------- bookings and cut-offs


async def test_new_booking_becomes_current_and_keeps_history(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    first = await add_booking(client, ws, sid)
    second = await add_booking(
        client, ws, sid, vessel_name="ROLLED OVER", carrier_id=first["carrier_id"]
    )
    bookings = (await client.get(f"{URL}/{sid}/bookings", headers=ws.headers())).json()
    assert [b["id"] for b in bookings] == [second["id"], first["id"]]
    assert [b["is_current"] for b in bookings] == [True, False]
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["current_booking"]["vessel_name"] == "ROLLED OVER"


async def test_booking_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    url = f"{URL}/{s['id']}/bookings"
    assert (await client.post(url, json={}, headers=ws.headers())).status_code == 422
    carrier = await make_party(client, ws, roles=["shipping_line"])
    r = await client.post(
        url,
        json={"carrier_id": carrier, "etd": iso(T0 + timedelta(days=5)), "eta": iso(T0)},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    r = await client.post(
        url, json={"carrier_id": carrier, "status": "cancelled"}, headers=ws.headers()
    )
    assert r.status_code == 422
    r = await client.post(
        url,
        json={"carrier_id": "01936f1e-0000-7000-8000-000000000000"},
        headers=ws.headers(),
    )
    assert r.status_code == 400


async def test_cancelling_the_current_booking_clears_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    b = await add_booking(client, ws, sid)
    r = await client.patch(
        f"{URL}/{sid}/bookings/{b['id']}", json={"status": "cancelled"}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert r.json()["is_current"] is False
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["current_booking"] is None
    assert detail["cutoffs"] == []
    r = await client.post(
        f"{URL}/{sid}/bookings/{b['id']}/confirm",
        json={"booking_number": "X1"},
        headers=ws.headers(),
    )
    assert r.status_code == 409


async def test_confirm_copies_dates_and_needs_a_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    b = await add_booking(client, ws, sid)
    url = f"{URL}/{sid}/bookings/{b['id']}/confirm"
    assert (await client.post(url, json={}, headers=ws.headers())).status_code == 422
    new_etd = T0 + timedelta(days=12)
    r = await client.post(
        url,
        json={
            "booking_number": "CONF-1",
            "etd": iso(new_etd),
            "eta": iso(new_etd + timedelta(days=20)),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 200
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["current_booking"]["booking_number"] == "CONF-1"
    assert detail["etd"].startswith(new_etd.date().isoformat())


async def test_confirming_an_old_booking_makes_it_current(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    old = await add_booking(client, ws, sid)
    await add_booking(client, ws, sid, carrier_id=old["carrier_id"])
    r = await client.post(
        f"{URL}/{sid}/bookings/{old['id']}/confirm",
        json={"booking_number": "OLD-1"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert r.json()["is_current"] is True
    current = [
        b
        for b in (await client.get(f"{URL}/{sid}/bookings", headers=ws.headers())).json()
        if b["is_current"]
    ]
    assert [b["id"] for b in current] == [old["id"]]


async def test_set_and_clear_a_cutoff(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    b = await add_booking(client, ws, sid)
    url = f"{URL}/{sid}/bookings/{b['id']}/cutoffs/dg"
    at = T0 + timedelta(days=8)
    r = await client.put(url, json={"at": iso(at)}, headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["dg_cutoff"] is not None
    v = await version_of(client, ws, sid)
    r = await client.put(url, json={"at": iso(at)}, headers=ws.headers())
    assert await version_of(client, ws, sid) == v  # unchanged: no bump
    r = await client.put(url, json={"at": None}, headers=ws.headers())
    assert r.json()["dg_cutoff"] is None
    bad = await client.put(
        f"{URL}/{sid}/bookings/{b['id']}/cutoffs/xyz", json={"at": None}, headers=ws.headers()
    )
    assert bad.status_code == 422
    r = await client.put(
        f"{URL}/{sid}/bookings/01936f1e-0000-7000-8000-000000000000/cutoffs/si",
        json={"at": None},
        headers=ws.headers(),
    )
    assert r.status_code == 404


async def test_cutoff_close_makes_risk_blocking(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    b = await add_booking(client, ws, sid)
    r = await client.put(
        f"{URL}/{sid}/bookings/{b['id']}/cutoffs/si",
        json={"at": iso(T0 + timedelta(hours=10))},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["risk_level"] == "blocking"
    assert detail["risk_reasons"][0]["code"] == "cutoff_imminent"
    assert detail["risk_reasons"][0]["message"].startswith("SI cut-off in ")
    # Submitting the SI clears it.
    await milestone(client, ws, sid, "SI_SUBMITTED", T0 - timedelta(minutes=5))
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["risk_level"] in ("watch", "on_track")
    assert all(r["code"] != "cutoff_imminent" for r in detail["risk_reasons"])
    assert next(c for c in detail["cutoffs"] if c["kind"] == "si")["done"] is True


# ---------------------------------------------------------------- containers


async def test_containers_with_contents(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    line = await add_line(client, ws, sid)
    b = await add_booking(client, ws, sid)
    r = await client.post(
        f"{URL}/{sid}/containers",
        json={
            "container_number": "csqu 305438-3",
            "size_type": "22g1",
            "booking_id": b["id"],
            "seal_numbers": ["SEAL1"],
            "tare_weight": "2200",
            "weight_unit": "KGM",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["container_number"] == "CSQU3054383"
    assert c["size_type"] == "22G1"
    assert c["contents"] == []
    r = await client.post(
        f"{URL}/{sid}/containers/{c['id']}/contents",
        json={
            "shipment_line_id": line["id"],
            "packages_count": 400,
            "gross_weight": "10200",
            "weight_unit": "KGM",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["contents"][0]["packages_count"] == 400
    # A packed line can't be removed.
    r = await client.delete(f"{URL}/{sid}/lines/{line['id']}", headers=ws.headers())
    assert r.status_code == 409
    r = await client.patch(
        f"{URL}/{sid}/containers/{c['id']}",
        json={"vgm_weight": "12600", "vgm_method": "method_2"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert r.json()["vgm_weight"] == "12600.0000"
    listed = (await client.get(f"{URL}/{sid}/containers", headers=ws.headers())).json()
    assert len(listed) == 1
    assert len(listed[0]["contents"]) == 1


async def test_container_number_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    url = f"{URL}/{s['id']}/containers"
    r = await client.post(url, json={"container_number": "CSQU3054384"}, headers=ws.headers())
    assert r.status_code == 422
    assert "check digit should be 3, not 4" in r.json()["errors"][0]["msg"]
    r = await client.post(url, json={"container_number": "CSQX3054383"}, headers=ws.headers())
    assert r.status_code == 422
    assert (
        await client.post(url, json={"container_number": "CSQU3054383"}, headers=ws.headers())
    ).status_code == 201
    r = await client.post(url, json={"container_number": "CSQU3054383"}, headers=ws.headers())
    assert r.status_code == 409
    # A container without a number yet is fine.
    assert (await client.post(url, json={}, headers=ws.headers())).status_code == 201
    r = await client.post(url, json={"tare_weight": "100"}, headers=ws.headers())
    assert r.status_code == 422
    r = await client.post(
        url,
        json={"booking_id": "01936f1e-0000-7000-8000-000000000000"},
        headers=ws.headers(),
    )
    assert r.status_code == 404


async def test_content_needs_line_and_container_of_this_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await make_shipment(client, ws)
    b = await make_shipment(client, ws, a["customer_id"])
    line_b = await add_line(client, ws, b["id"])
    c = (await client.post(f"{URL}/{a['id']}/containers", json={}, headers=ws.headers())).json()
    r = await client.post(
        f"{URL}/{a['id']}/containers/{c['id']}/contents",
        json={"shipment_line_id": line_b["id"], "packages_count": 1},
        headers=ws.headers(),
    )
    assert r.status_code == 404
    r = await client.post(
        f"{URL}/{b['id']}/containers/{c['id']}/contents",
        json={"shipment_line_id": line_b["id"], "packages_count": 1},
        headers=ws.headers(),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- milestones


async def test_milestones_upsert_by_code(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await client.post(
        f"{URL}/{sid}/milestones",
        json={"code": "SAILED", "planned_at": iso(T0 + timedelta(days=3)), "location": "innsa"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "Sailed"
    assert r.json()["location"] == "INNSA"
    v = await version_of(client, ws, sid)
    await milestone(client, ws, sid, "SAILED", T0 - timedelta(hours=2))
    rows = (await client.get(f"{URL}/{sid}/milestones", headers=ws.headers())).json()
    assert len(rows) == 1
    assert rows[0]["planned_at"] is not None
    assert rows[0]["actual_at"] is not None
    assert await version_of(client, ws, sid) == v + 1
    # Same again: no change, no bump.
    r = await client.post(
        f"{URL}/{sid}/milestones",
        json={"code": "SAILED", "location": "INNSA"},
        headers=ws.headers(),
    )
    assert r.status_code == 422  # needs a time
    await milestone(client, ws, sid, "SAILED", T0 - timedelta(hours=2))
    assert await version_of(client, ws, sid) == v + 1


async def test_actual_milestone_in_the_future_is_400(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    r = await client.post(
        f"{URL}/{s['id']}/milestones",
        json={"code": "ARRIVED", "actual_at": iso(T0 + timedelta(days=2))},
        headers=ws.headers(),
    )
    assert r.status_code == 400
    r = await client.post(
        f"{URL}/{s['id']}/milestones",
        json={"code": "TELEPORTED", "actual_at": iso(T0)},
        headers=ws.headers(),
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- tasks


async def test_tasks_lifecycle(client: httpx.AsyncClient, ws: Workspace) -> None:
    """A shipment's tasks are on the generic tasks API (ADR 0081); the coordinator still writes
    them, so each task write bumps the shipment's version."""
    s = await make_shipment(client, ws)
    sid = s["id"]
    ops = await ws.add_member(Role.OPS, name="Ops Synthetic")
    ops_user = (await client.get("/api/v1/me", headers=ops)).json()["user_id"]
    r = await client.post(
        TASKS,
        json=task_body(
            sid,
            title="Send SI draft",
            assignee_user_id=ops_user,
            due_at=iso(T0 + timedelta(days=2)),
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    task = r.json()
    assert (task["status"], task["source"]) == ("open", "manual")
    assert (task["subject_type"], task["subject_id"]) == ("shipment", sid)
    assert await version_of(client, ws, sid) == s["version"] + 1
    r = await client.patch(
        f"{TASKS}/{task['id']}",
        json={"status": "done"},
        headers={**ops, "If-Match": r.headers["ETag"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["completed_at"] is not None
    assert await version_of(client, ws, sid) == s["version"] + 2
    open_tasks = await client.get(
        TASKS,
        params={"subject_type": "shipment", "subject_id": sid, "open": True},
        headers=ws.headers(),
    )
    assert open_tasks.json()["items"] == []
    r = await client.patch(
        f"{TASKS}/{task['id']}",
        json={"status": "open"},
        headers={**ws.headers(), "If-Match": r.headers["ETag"]},
    )
    assert r.json()["completed_at"] is None
    r = await client.post(
        TASKS,
        json=task_body(sid, title="x", assignee_user_id="01936f1e-0000-7000-8000-000000000000"),
        headers=ws.headers(),
    )
    assert r.status_code == 400
    r = await client.post(
        TASKS, json=task_body(sid, title="x", about_type="booking"), headers=ws.headers()
    )
    assert r.status_code == 422
    r = await client.patch(
        f"{TASKS}/01936f1e-0000-7000-8000-000000000000",
        json={"status": "done"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404


async def test_the_former_shipment_task_routes_are_gone(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0081 renames without aliases: the old paths are 404."""
    s = await make_shipment(client, ws)
    sid = s["id"]
    task = (
        await client.post(TASKS, json=task_body(sid, title="Kept"), headers=ws.headers())
    ).json()
    h = {**ws.headers(), "If-Match": f'W/"{s["version"]}"'}
    assert (await client.get(f"{URL}/{sid}/tasks", headers=h)).status_code == 404
    assert (
        await client.post(f"{URL}/{sid}/tasks", json={"title": "x"}, headers=h)
    ).status_code == 404
    assert (
        await client.patch(f"{URL}/{sid}/tasks/{task['id']}", json={"title": "y"}, headers=h)
    ).status_code == 404


async def test_overdue_task_puts_shipment_on_watch(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await client.post(
        TASKS,
        json=task_body(sid, title="Chase CoO", due_at=iso(T0 - timedelta(days=1))),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["risk_level"] == "watch"
    assert detail["risk_reasons"][0]["message"] == "1 overdue task(s)"
    assert len(detail["open_tasks"]) == 1


async def test_writes_to_a_foreign_shipment_are_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await make_shipment(client, other_ws)
    sid = s["id"]
    for path, body in [
        ("lines", {"description": "x", "quantity": "1", "quantity_unit": "KGM"}),
        ("containers", {}),
        ("tasks", {"title": "x"}),
        ("milestones", {"code": "CARGO_READY", "planned_at": iso(T0)}),
    ]:
        r = await client.post(f"{URL}/{sid}/{path}", json=body, headers=ws.headers())
        assert r.status_code == 404, path
        r = await client.get(f"{URL}/{sid}/{path}", headers=ws.headers())
        assert r.status_code == 404, path
    assert (await client.get(f"{URL}/{sid}/bookings", headers=ws.headers())).status_code == 404
    assert (await client.get(f"{URL}/{sid}/timeline", headers=ws.headers())).status_code == 404
