"""Workspace holiday overrides (#35) against real Postgres: add/remove/list/archive, business-day
arithmetic, isolation between workspaces, permissions, audit and events."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from tests.integration.conftest import Workspace

URL = "/api/v1/calendar/holidays"
DAYS = "/api/v1/calendar/business-days"


def body(**over: Any) -> dict[str, Any]:
    return {
        "country": "US",
        "day": "2027-03-10",
        "kind": "add",
        "reason": "Port closure",
        **over,
    }


async def add(client: httpx.AsyncClient, ws: Workspace, **over: Any) -> dict[str, Any]:
    r = await client.post(URL, json=body(**over), headers=ws.headers())
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


async def after(
    client: httpx.AsyncClient, ws: Workspace, country: str, start: str, days: int = 1
) -> dict[str, Any]:
    r = await client.get(
        DAYS, params={"country": country, "from": start, "days": days}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def test_ac1_added_holiday_skipped(client: httpx.AsyncClient, ws: Workspace) -> None:
    # The ticket's own example: SA, Eid al-Fitr announced for 2027-03-10.
    created = await client.post(
        URL,
        json={
            "country": "SA",
            "day": "2027-03-10",
            "kind": "add",
            "reason": "Eid al-Fitr announced",
        },
        headers=ws.headers(),
    )
    assert created.status_code == 201, created.text
    assert created.json()["subdivision"] is None
    assert created.json()["archived_at"] is None
    got = await after(client, ws, "SA", "2027-03-09")
    assert got["calendar_known"] is True
    # The library already lists Eid for SA (9-12 March, estimated), so this request is 201 and
    # the answer is the library's own; the override alone is proven below with the US.
    assert got["date"] == "2027-03-15"
    # The library has no holiday on 2027-03-10 for the US: the override alone moves the answer.
    assert (await after(client, ws, "US", "2027-03-09"))["date"] == "2027-03-10"
    await add(client, ws)
    assert (await after(client, ws, "US", "2027-03-09"))["date"] == "2027-03-11"


async def test_ac2_remove_makes_library_holiday_a_business_day(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    assert (await after(client, ws, "US", "2026-12-24"))["date"] == "2026-12-28"
    await add(client, ws, day="2026-12-25", kind="remove", reason="Open for the port")
    assert (await after(client, ws, "US", "2026-12-24"))["date"] == "2026-12-25"
    # only for that workspace
    assert (await after(client, other_ws, "US", "2026-12-24"))["date"] == "2026-12-28"


async def test_ac3_lists_library_holidays_and_overrides(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    added = await add(client, ws, day="2027-03-10")
    r = await client.get(URL, params={"country": "US", "year": 2027}, headers=ws.headers())
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["calendar_known"] is True
    items = {(i["day"], i["source"]): i for i in data["items"]}
    xmas = items[("2027-12-25", "library")]
    assert xmas["name"] == "Christmas Day"
    assert xmas["kind"] is None
    assert xmas["override_id"] is None
    mine = items[("2027-03-10", "workspace")]
    assert (mine["kind"], mine["override_id"], mine["name"]) == ("add", added["id"], "Port closure")
    assert [i["day"] for i in data["items"]] == sorted(i["day"] for i in data["items"])
    # a real library holiday that is removed
    dropped = await add(client, ws, day="2027-07-05", kind="remove", reason="Open")
    r = await client.get(URL, params={"country": "US", "year": 2027}, headers=ws.headers())
    july = [i for i in r.json()["items"] if i["day"] == "2027-07-05"]
    assert [(i["source"], i["kind"], i["override_id"]) for i in july] == [
        ("workspace", "remove", dropped["id"])
    ]
    assert july[0]["name"].startswith("Independence Day")


async def test_ac4_duplicate_409_and_delete_archives(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await add(client, ws)
    dup = await client.post(URL, json=body(kind="remove"), headers=ws.headers())
    assert dup.status_code == 409, dup.text
    assert dup.json()["details"]["code"] == "holiday_override_exists"
    # a region the pack uses is another slot
    gb = await client.post(URL, json=body(country="GB", subdivision="ENG"), headers=ws.headers())
    assert gb.status_code == 201, gb.text

    gone = await client.delete(f"{URL}/{first['id']}", headers=ws.headers())
    assert gone.status_code == 204
    assert (await after(client, ws, "US", "2027-03-09"))["date"] == "2027-03-10"
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        archived = (
            await s.execute(
                text("SELECT archived_at FROM holiday_overrides WHERE id = :i"),
                {"i": uuid.UUID(first["id"])},
            )
        ).scalar_one()
    assert archived is not None  # the row is kept
    assert (await client.delete(f"{URL}/{first['id']}", headers=ws.headers())).status_code == 404
    # the slot is free again
    assert (await client.post(URL, json=body(), headers=ws.headers())).status_code == 201


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await add(client, ws)
    assert (await after(client, other_ws, "US", "2027-03-09"))["date"] == "2027-03-10"
    listing = await client.get(
        URL, params={"country": "US", "year": 2027}, headers=other_ws.headers()
    )
    assert all(i["source"] == "library" for i in listing.json()["items"])
    r = await client.delete(f"{URL}/{mine['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    assert (await after(client, ws, "US", "2027-03-09"))["date"] == "2027-03-11"
    # the other workspace can add the same day: no clash across tenants
    assert (await client.post(URL, json=body(), headers=other_ws.headers())).status_code == 201


async def test_ac6_viewer_reads_but_cannot_write_and_writes_are_audited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    assert (
        await client.get(
            DAYS, params={"country": "US", "from": "2027-03-09", "days": 1}, headers=viewer
        )
    ).status_code == 200
    assert (
        await client.get(URL, params={"country": "US", "year": 2027}, headers=viewer)
    ).status_code == 200
    assert (await client.post(URL, json=body(), headers=viewer)).status_code == 403
    created = await add(client, ws)
    assert (await client.delete(f"{URL}/{created['id']}", headers=viewer)).status_code == 403
    sales = await ws.add_member(Role.SALES)
    assert (await client.post(URL, json=body(day="2027-03-12"), headers=sales)).status_code == 403
    assert (await client.delete(f"{URL}/{created['id']}", headers=ws.headers())).status_code == 204

    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    oid = uuid.UUID(created["id"])
    async with tenant_session(ctx, ws.sessions) as s:
        audits = (
            (await s.execute(select(AuditLog.action).where(AuditLog.subject_id == oid)))
            .scalars()
            .all()
        )
        events = (
            (await s.execute(select(DomainEvent.type).where(DomainEvent.subject_id == oid)))
            .scalars()
            .all()
        )
    assert sorted(audits) == ["archive", "create"]
    assert sorted(events) == [
        "calendar.holiday_override.archived",
        "calendar.holiday_override.created",
    ]


async def test_idempotent_create_replays(client: httpx.AsyncClient, ws: Workspace) -> None:
    headers = {**ws.headers(), "Idempotency-Key": f"k-{uuid.uuid4()}"}
    a = await client.post(URL, json=body(), headers=headers)
    b = await client.post(URL, json=body(), headers=headers)
    assert (a.status_code, b.status_code) == (201, 201)
    assert a.json()["id"] == b.json()["id"]


async def test_validation_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    r = await client.post(URL, json=body(country="ZZ"), headers=h)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "country_unknown"
    assert (await client.post(URL, json=body(kind="skip"), headers=h)).status_code == 422
    assert (await client.post(URL, json=body(reason=""), headers=h)).status_code == 422
    assert (await client.post(URL, json=body(day="2027-02-30"), headers=h)).status_code == 422
    assert (
        await client.get(URL, params={"country": "ZZ", "year": 2027}, headers=h)
    ).status_code == 422
    q = {"country": "ZZ", "from": "2027-03-09", "days": 1}
    assert (await client.get(DAYS, params=q, headers=h)).status_code == 422
    assert (await client.delete(f"{URL}/{uuid.uuid4()}", headers=h)).status_code == 404


async def test_business_days_without_a_pack_calendar(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # A real country with no calendar row: Saturday-Sunday only, and it says so.
    got = await after(client, ws, "NZ", "2027-03-12")  # a Friday
    assert got == {"date": "2027-03-15", "calendar_known": False}


async def test_subdivision_is_stored_in_one_form(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    first = await client.post(URL, json=body(country="GB", subdivision="eng"), headers=h)
    assert first.status_code == 201, first.text
    assert first.json()["subdivision"] == "GB-ENG"
    again = await client.post(URL, json=body(country="GB", subdivision="GB-ENG"), headers=h)
    assert again.status_code == 409, again.text
    assert again.json()["details"]["code"] == "holiday_override_exists"
    # a region the pack does not use, or one of another country: 422
    for country, sub in (("US", "CA"), ("GB", "NIR"), ("GB", "US-ENG"), ("GB", "-")):
        r = await client.post(URL, json=body(country=country, subdivision=sub), headers=h)
        assert r.status_code == 422, (country, sub, r.text)
        assert r.json()["details"]["code"] == "subdivision_unknown"


async def test_list_shows_every_live_override(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    wide = await add(client, ws, country="GB", day="2027-03-10", reason="Wide")
    regional = await add(
        client, ws, country="GB", subdivision="ENG", day="2027-03-10", reason="England"
    )
    on_holiday = await add(
        client, ws, country="GB", day="2027-03-29", reason="Redundant"
    )  # Easter Monday
    no_holiday = await add(
        client, ws, country="GB", day="2027-04-05", kind="remove", reason="Nothing"
    )
    real = await add(
        client, ws, country="GB", day="2027-03-26", kind="remove", reason="Open"
    )  # Good Friday
    r = await client.get(URL, params={"country": "GB", "year": 2027}, headers=h)
    data = r.json()
    effective = {o["override_id"]: o["effective"] for o in data["overrides"]}
    assert effective == {
        wide["id"]: True,
        regional["id"]: True,
        on_holiday["id"]: False,
        no_holiday["id"]: False,
        real["id"]: True,
    }
    # both overrides of the same day show in the calendar view
    march10 = [i for i in data["items"] if i["day"] == "2027-03-10"]
    assert sorted(i["override_id"] for i in march10) == sorted([wide["id"], regional["id"]])
    # every one of them can be undone
    for oid in effective:
        assert (await client.delete(f"{URL}/{oid}", headers=h)).status_code == 204
    again = await client.get(URL, params={"country": "GB", "year": 2027}, headers=h)
    assert again.json()["overrides"] == []


async def test_business_days_contract_example(client: httpx.AsyncClient, ws: Workspace) -> None:
    # Thanksgiving (26 Nov 2026) is skipped: 10 business days after Fri 20 Nov is Mon 7 Dec.
    assert await after(client, ws, "US", "2026-11-20", 10) == {
        "date": "2026-12-07",
        "calendar_known": True,
    }
