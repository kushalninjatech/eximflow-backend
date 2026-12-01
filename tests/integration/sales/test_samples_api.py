"""Samples over HTTP (SMP-01..05, ADR 0137): request → prepared → dispatched (courier, tracking,
feedback reminder) → feedback → converted to a quotation; validation and state refusals, If-Match,
idempotency, archive, cost visibility, the feedback reminder task, record-framework subjects and
tenant isolation."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.sample import Sample
from app.repositories.unit_of_work import UnitOfWork
from app.services.sample_timers import handle_feedback_due
from app.services.timer_handlers import TimerJob, registry
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, Master, master, requirement
from tests.integration.sales.support import ok, problem

URL = "/api/v1/samples"
TODAY = clock.now().date()


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def ctx_for(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM, actor_id=None)


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


def body(m: Master, **kw: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "customer_id": m.customer,
        "purpose": "Pre-order quality approval",
        "ship_to": "Rhein Chemie Synthetic, Werkstrasse 1, Hamburg",
        "lines": [
            {
                "product_id": m.acetone,
                "description": "Acetone 99.5% sample",
                "quantity": "2",
                "unit": "KGM",
            }
        ],
        "cost_currency": "INR",
        "goods_cost": "450.00",
    }
    data.update(kw)
    return data


async def create(client: httpx.AsyncClient, ws: Workspace, m: Master, **kw: Any) -> dict[str, Any]:
    r = await client.post(URL, json=body(m, **kw), headers=ws.headers())
    return await ok(r, 201)


async def dispatched(
    client: httpx.AsyncClient, ws: Workspace, m: Master, **kw: Any
) -> dict[str, Any]:
    s = await create(client, ws, m)
    payload = {"courier_name": "Synthetic Courier", "tracking_number": "SC123456789IN", **kw}
    return await ok(
        await client.post(
            f"{URL}/{s['id']}/dispatch",
            json=payload,
            headers={**ws.headers(), **match(s["version"])},
        )
    )


async def timers(ws: Workspace, sample_id: str) -> list[tuple[str, str, Any]]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        rows = await s.execute(
            text(
                "SELECT kind, status, payload FROM timers WHERE subject_id = :id ORDER BY created_at"
            ),
            {"id": uuid.UUID(sample_id)},
        )
        return [(r[0], r[1], r[2]) for r in rows.all()]


async def test_sample_from_enquiry_to_quotation(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    enquiry = await requirement(client, ws, m.customer)
    s = await create(client, ws, m, requirement_id=enquiry["id"])
    assert s["ref"].startswith("SMP-")
    assert (s["status"], s["requested_on"], s["requirement_id"]) == (
        "requested",
        TODAY.isoformat(),
        enquiry["id"],
    )
    assert s["costs_visible"] is True
    assert (s["goods_cost"], s["total_cost"]) == ("450.0000", "450.0000")
    got = await client.get(f"{URL}/{s['id']}", headers=ws.headers())
    assert got.headers["ETag"] == 'W/"1"'

    prepared = await ok(
        await client.post(
            f"{URL}/{s['id']}/transitions",
            json={"to": "prepared"},
            headers={**ws.headers(), **match(1)},
        )
    )
    assert (prepared["status"], prepared["prepared_on"]) == ("prepared", TODAY.isoformat())

    sent = await ok(
        await client.post(
            f"{URL}/{s['id']}/dispatch",
            json={
                "courier_name": "Synthetic Courier",
                "tracking_number": "SC123456789IN",
                "courier_cost": "1200.00",
            },
            headers={**ws.headers(), **match(prepared["version"])},
        )
    )
    assert sent["status"] == "dispatched"
    assert sent["feedback_due_on"] == (TODAY + timedelta(days=14)).isoformat()
    assert (sent["courier_cost"], sent["total_cost"]) == ("1200.0000", "1650.0000")
    assert [(k, st) for k, st, _ in await timers(ws, s["id"])] == [
        ("sample.feedback_due", "pending")
    ]

    # Moving the reminder date moves the timer.
    later = (TODAY + timedelta(days=20)).isoformat()
    moved = await ok(
        await client.patch(
            f"{URL}/{s['id']}",
            json={"feedback_due_on": later},
            headers={**ws.headers(), **match(sent["version"])},
        )
    )
    pending = [t for t in await timers(ws, s["id"]) if t[1] == "pending"]
    assert [t[2]["feedback_due_on"] for t in pending] == [later]

    approved = await ok(
        await client.post(
            f"{URL}/{s['id']}/feedback",
            json={"outcome": "approved", "notes": "Purity within spec"},
            headers={**ws.headers(), **match(moved["version"])},
        )
    )
    assert (approved["status"], approved["feedback_on"]) == ("approved", TODAY.isoformat())
    assert all(st != "pending" for _, st, _ in await timers(ws, s["id"]))

    line_id = approved["lines"][0]["id"]
    converted = await ok(
        await client.post(
            f"{URL}/{s['id']}/convert-to-quotation",
            json={
                "currency": "USD",
                "incoterm": "CIF",
                "incoterm_place": "Hamburg",
                "lines": [{"sample_line_id": line_id, "quantity": "16000", "unit_price": "1.25"}],
            },
            headers={**ws.headers(), **match(approved["version"])},
        ),
        201,
    )
    assert converted["sample"]["status"] == "converted"
    assert converted["sample"]["quotation_ref"] == converted["quotation_ref"]
    quotation = await ok(
        await client.get(f"{QT}/{converted['quotation_id']}", headers=ws.headers())
    )
    assert quotation["status"] == "draft"
    assert quotation["requirement_id"] == enquiry["id"]
    assert quotation["lines"][0]["product_id"] == m.acetone
    assert quotation["lines"][0]["quantity"] == "16000.0000"

    history = await ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "sample", "subject_id": s["id"]},
            headers=ws.headers(),
        )
    )
    assert len(history["items"]) == 6
    events = await ok(await client.get("/api/v1/activity", headers=ws.headers()))
    sample_events = [e for e in events["items"] if e.get("subject_id") == s["id"]]
    assert sample_events
    for e in sample_events:
        assert "goods_cost" not in (e.get("payload") or {})


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"customer_id": None}, None),
        ({"lines": []}, None),
        ({"goods_cost": "1.5", "cost_currency": None}, "cost_currency_required"),
        ({"required_by": "2000-01-01"}, "required_before_request"),
        (
            {
                "lines": [
                    {
                        "product_id": str(uuid.uuid4()),
                        "description": "x",
                        "quantity": "1",
                        "unit": "KGM",
                    }
                ]
            },
            "product_not_found",
        ),
        ({"goods_cost": 1.5}, None),
    ],
)
async def test_create_is_validated(
    client: httpx.AsyncClient, ws: Workspace, m: Master, change: dict[str, Any], code: str | None
) -> None:
    data = body(m, **change)
    if data.get("customer_id") is None:
        data["customer_id"] = str(uuid.uuid4())
        code = "customer_not_found"
    problem(await client.post(URL, json=data, headers=ws.headers()), 422, code)


async def test_customer_and_enquiry_must_fit(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    problem(
        await client.post(URL, json=body(m, customer_id=m.supplier), headers=ws.headers()),
        422,
        "not_a_customer",
    )
    enquiry = await requirement(client, ws, m.customer2)
    problem(
        await client.post(URL, json=body(m, requirement_id=enquiry["id"]), headers=ws.headers()),
        422,
        "requirement_other_customer",
    )
    problem(
        await client.post(
            URL, json=body(m, requirement_id=str(uuid.uuid4())), headers=ws.headers()
        ),
        422,
        "requirement_not_found",
    )


async def test_dispatch_and_feedback_refusals(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    url = f"{URL}/{s['id']}"
    h = ws.headers()
    future = (TODAY + timedelta(days=1)).isoformat()
    problem(
        await client.post(
            f"{url}/dispatch", json={"courier_name": "X", "dispatched_on": future}, headers=h
        ),
        422,
        "dispatch_future",
    )
    problem(
        await client.post(
            f"{url}/dispatch",
            json={"courier_name": "X", "feedback_due_on": (TODAY - timedelta(days=1)).isoformat()},
            headers=h,
        ),
        422,
        "feedback_due_before_dispatch",
    )
    problem(
        await client.post(f"{url}/feedback", json={"outcome": "approved"}, headers=h),
        409,
        "sample_not_dispatched",
    )
    problem(
        await client.post(
            f"{url}/convert-to-quotation",
            json={
                "currency": "USD",
                "incoterm": "FOB",
                "lines": [{"sample_line_id": s["lines"][0]["id"], "quantity": "1"}],
            },
            headers=h,
        ),
        409,
        "sample_not_approved",
    )
    problem(
        await client.post(f"{url}/transitions", json={"to": "cancelled"}, headers=h),
        409,
        "reason_required",
    )
    problem(await client.post(f"{url}/transitions", json={"to": "dispatched"}, headers=h), 422)
    sent = await ok(await client.post(f"{url}/dispatch", json={"courier_name": "X"}, headers=h))
    problem(
        await client.post(f"{url}/dispatch", json={"courier_name": "X"}, headers=h),
        409,
        "sample_not_dispatchable",
    )
    problem(
        await client.post(f"{url}/transitions", json={"to": "cancelled", "reason": "x"}, headers=h),
        409,
        "bad_transition",
    )
    problem(await client.post(f"{url}/feedback", json={"outcome": "rejected"}, headers=h), 422)
    problem(
        await client.patch(
            url, json={"purpose": "changed"}, headers={**h, **match(sent["version"])}
        ),
        409,
        "sample_not_editable",
    )
    rejected = await ok(
        await client.post(
            f"{url}/feedback", json={"outcome": "rejected", "notes": "Too much water"}, headers=h
        )
    )
    assert rejected["status"] == "rejected"
    problem(await client.post(f"{url}/feedback", json={"outcome": "approved"}, headers=h), 409)


async def test_conversion_lines_are_checked(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(
        client,
        ws,
        m,
        lines=[{"description": "Free-text sample", "quantity": "1", "unit": "KGM"}],
    )
    h = ws.headers()
    await ok(await client.post(f"{URL}/{s['id']}/dispatch", json={"courier_name": "X"}, headers=h))
    await ok(
        await client.post(f"{URL}/{s['id']}/feedback", json={"outcome": "approved"}, headers=h)
    )
    convert = {
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [{"sample_line_id": str(uuid.uuid4()), "quantity": "1"}],
    }
    problem(
        await client.post(f"{URL}/{s['id']}/convert-to-quotation", json=convert, headers=h),
        422,
        "sample_line_unknown",
    )
    convert["lines"][0]["sample_line_id"] = s["lines"][0]["id"]  # type: ignore[index]
    problem(
        await client.post(f"{URL}/{s['id']}/convert-to-quotation", json=convert, headers=h),
        422,
        "sample_line_no_product",
    )


async def test_if_match_and_idempotency(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    url = f"{URL}/{s['id']}"
    problem(await client.patch(url, json={"notes": "x"}, headers=ws.headers()), 428)
    problem(await client.patch(url, json={"notes": "x"}, headers={**ws.headers(), **match(9)}), 412)
    problem(
        await client.post(
            f"{url}/transitions", json={"to": "prepared"}, headers={**ws.headers(), **match(9)}
        ),
        412,
    )
    edited = await ok(
        await client.patch(
            url,
            json={
                "notes": "Send with the CoA",
                "lines": [{"description": "New", "quantity": "3", "unit": "KGM"}],
            },
            headers={**ws.headers(), **match(1)},
        )
    )
    assert (edited["version"], edited["notes"], len(edited["lines"])) == (2, "Send with the CoA", 1)

    key = {"Idempotency-Key": f"smp-{uuid.uuid4()}"}
    first = await client.post(URL, json=body(m), headers={**ws.headers(), **key})
    again = await client.post(URL, json=body(m), headers={**ws.headers(), **key})
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]


async def test_archive_only_requested_samples(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    url = f"{URL}/{s['id']}"
    problem(await client.delete(url, headers=ws.headers()), 428)
    r = await client.delete(url, headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    got = await ok(await client.get(url, headers=ws.headers()))
    assert got["archived_at"] is not None
    listed = await ok(await client.get(URL, headers=ws.headers()))
    assert s["id"] not in {x["id"] for x in listed["items"]}
    every = await ok(
        await client.get(URL, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert s["id"] in {x["id"] for x in every["items"]}
    sales = await ws.add_member(Role.SALES)
    problem(await client.get(URL, params={"include_archived": "true"}, headers=sales), 403)
    problem(
        await client.patch(url, json={"notes": "x"}, headers={**ws.headers(), **match(2)}),
        409,
        "subject_archived",
    )
    problem(await client.delete(url, headers={**ws.headers(), **match(2)}), 409, "subject_archived")
    sent = await dispatched(client, ws, m)
    problem(
        await client.delete(
            f"{URL}/{sent['id']}", headers={**ws.headers(), **match(sent["version"])}
        ),
        409,
        "not_a_draft",
    )


async def test_list_filters_and_paging(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    a = await create(client, ws, m)
    b = await dispatched(client, ws, m)
    c = await create(client, ws, m, customer_id=m.customer2)
    by_status = await ok(
        await client.get(URL, params={"status": "dispatched"}, headers=ws.headers())
    )
    assert [x["id"] for x in by_status["items"]] == [b["id"]]
    by_customer = await ok(
        await client.get(URL, params={"customer_id": m.customer2}, headers=ws.headers())
    )
    assert [x["id"] for x in by_customer["items"]] == [c["id"]]
    by_tracking = await ok(await client.get(URL, params={"q": "SC1234"}, headers=ws.headers()))
    assert [x["id"] for x in by_tracking["items"]] == [b["id"]]
    page = await ok(await client.get(URL, params={"limit": 2}, headers=ws.headers()))
    assert len(page["items"]) == 2
    rest = await ok(
        await client.get(
            URL, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert {x["id"] for x in page["items"] + rest["items"]} == {a["id"], b["id"], c["id"]}


async def test_viewers_read_without_costs_and_cannot_write(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    viewer = await ws.add_member(Role.VIEWER)
    seen = await ok(await client.get(f"{URL}/{s['id']}", headers=viewer))
    assert seen["costs_visible"] is False
    assert (
        seen["goods_cost"],
        seen["courier_cost"],
        seen["total_cost"],
        seen["cost_currency"],
    ) == (
        None,
        None,
        None,
        None,
    )
    listed = await ok(await client.get(URL, headers=viewer))
    assert all(x["goods_cost"] is None for x in listed["items"])
    problem(await client.post(URL, json=body(m), headers=viewer), 403)
    problem(
        await client.post(f"{URL}/{s['id']}/dispatch", json={"courier_name": "X"}, headers=viewer),
        403,
    )
    finance = await ws.add_member(Role.FINANCE)
    assert (await ok(await client.get(f"{URL}/{s['id']}", headers=finance)))[
        "goods_cost"
    ] == "450.0000"


async def test_other_workspaces_never_see_a_sample(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    problem(await client.get(f"{URL}/{s['id']}", headers=other_ws.headers()), 404)
    problem(
        await client.post(
            f"{URL}/{s['id']}/dispatch", json={"courier_name": "X"}, headers=other_ws.headers()
        ),
        404,
    )
    assert (await ok(await client.get(URL, headers=other_ws.headers())))["items"] == []
    async with tenant_session(ctx_for(other_ws), other_ws.sessions) as session:
        assert await session.get(Sample, uuid.UUID(s["id"])) is None


async def test_samples_are_record_subjects(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    s = await create(client, ws, m)
    comment = await client.post(
        "/api/v1/comments",
        json={"subject_type": "sample", "subject_id": s["id"], "body": "Courier booked"},
        headers=ws.headers(),
    )
    await ok(comment, 201)
    found = await ok(
        await client.get("/api/v1/lookup", params={"ref": s["ref"]}, headers=ws.headers())
    )
    assert [(h["subject_type"], h["subject_id"]) for h in found["matches"]] == [("sample", s["id"])]


async def test_the_feedback_reminder_adds_one_task(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    sent = await dispatched(client, ws, m)
    assert registry.get("sample.feedback_due") is handle_feedback_due
    (_, _, payload) = (await timers(ws, sent["id"]))[0]
    job = TimerJob(
        id=uuid.uuid4(),
        kind="sample.feedback_due",
        subject_type="sample",
        subject_id=uuid.UUID(sent["id"]),
        due_at=clock.now(),
        payload=payload,
        dedupe_key=f"sample.feedback_due:{sent['id']}:{payload['feedback_due_on']}",
    )
    for _ in range(2):  # a redelivered timer adds nothing
        async with tenant_session(ctx_for(ws), ws.sessions) as s:
            await handle_feedback_due(ctx_for(ws), UnitOfWork(s), job)
    tasks = await ok(
        await client.get(
            "/api/v1/tasks",
            params={"subject_type": "sample", "subject_id": sent["id"]},
            headers=ws.headers(),
        )
    )
    assert len(tasks["items"]) == 1
    assert sent["ref"] in tasks["items"][0]["title"]
    # Once feedback is recorded a late timer does nothing.
    await ok(
        await client.post(
            f"{URL}/{sent['id']}/feedback", json={"outcome": "approved"}, headers=ws.headers()
        )
    )
    stale = TimerJob(**{**job.__dict__, "id": uuid.uuid4(), "dedupe_key": "other"})
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await handle_feedback_due(ctx_for(ws), UnitOfWork(s), stale)
    again = await ok(
        await client.get(
            "/api/v1/tasks",
            params={"subject_type": "sample", "subject_id": sent["id"]},
            headers=ws.headers(),
        )
    )
    assert len(again["items"]) == 1
