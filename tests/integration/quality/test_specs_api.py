"""Specifications per product grade (PRD-03e, PRD-06; ADR 0133): drafts, putting a version in
force, superseding, frozen versions, archive with dependents, permissions, concurrency."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    PRODUCTS,
    code,
    inspection,
    match,
    ok,
    parameters,
    product,
    spec,
)

pytestmark = pytest.mark.asyncio


async def test_a_draft_takes_the_products_grade_and_prints_each_limit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/specs", json={"parameters": parameters()}, headers=ws.headers()
    )
    draft = ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert (draft["grade"], draft["revision"], draft["status"]) == ("Technical", 1, "draft")
    assert [x["specification"] for x in draft["parameters"]] == [
        ">= 99.5 %",
        "<= 0.5 %",
        "<= 10 Hazen",
        "Clear colourless liquid",
    ]
    assert draft["parameters"][0]["min_value"] == "99.5"
    assert draft["parameters"][0]["typical_value"] == "99.8"
    assert [x["position"] for x in draft["parameters"]] == [0, 1, 2, 3]
    no_grade = await product(client, ws, grade=None)
    other = ok(
        await client.post(f"{PRODUCTS}/{no_grade['id']}/specs", json={}, headers=ws.headers()),
        201,
    )
    assert other["grade"] == "Standard"


@pytest.mark.parametrize(
    ("parameter", "message"),
    [
        ({"name": "Appearance", "kind": "text", "max_value": "1"}, "accepted answers"),
        ({"name": "Water", "accepted_values": ["Low"]}, "limits, not accepted answers"),
        ({"name": "Water", "min_value": "2", "max_value": "1"}, "minimum is above"),
        ({"name": "Water", "max_value": 0.5}, "string"),
        ({"name": "Water", "round_to": 9}, "less than or equal"),
        ({"name": ""}, "at least 1"),
    ],
)
async def test_parameter_validation(
    client: httpx.AsyncClient, ws: Workspace, parameter: dict[str, object], message: str
) -> None:
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/specs", json={"parameters": [parameter]}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert message in r.text


async def test_a_parameter_name_twice_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/specs",
        json={"parameters": [{"name": "Water"}, {"name": " water "}]},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert code(r) == "parameter_duplicate"


async def test_putting_in_force_needs_a_date_and_parameters(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    url = f"{PRODUCTS}/{p['id']}/specs"
    empty = ok(
        await client.post(url, json={"effective_from": "2026-01-01"}, headers=ws.headers()), 201
    )
    r = await client.patch(
        f"{url}/{empty['id']}", json={"status": "active"}, headers={**ws.headers(), **match(1)}
    )
    assert (r.status_code, code(r)) == (409, "spec_no_parameters")
    undated = ok(
        await client.post(url, json={"parameters": parameters()}, headers=ws.headers()), 201
    )
    r = await client.patch(
        f"{url}/{undated['id']}", json={"status": "active"}, headers={**ws.headers(), **match(1)}
    )
    assert (r.status_code, code(r)) == (422, "effective_from_required")


async def test_a_new_version_supersedes_the_one_in_force(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    v1 = await spec(client, ws, p["id"], effective_from="2026-01-01")
    assert (v1["status"], v1["status_label"], v1["revision"]) == ("active", "In force", 1)
    assert v1["activated_at"] is not None
    v2 = ok(
        await client.post(
            f"{PRODUCTS}/{p['id']}/specs",
            json={"based_on_spec_id": v1["id"], "effective_from": "2026-06-01"},
            headers=ws.headers(),
        ),
        201,
    )
    assert v2["revision"] == 2
    assert v2["based_on_id"] == v1["id"]
    # Parameters were copied from v1.
    assert [x["name"] for x in v2["parameters"]] == [x["name"] for x in v1["parameters"]]
    assert {x["id"] for x in v2["parameters"]}.isdisjoint({x["id"] for x in v1["parameters"]})
    active = ok(
        await client.patch(
            f"{PRODUCTS}/{p['id']}/specs/{v2['id']}",
            json={"status": "active"},
            headers={**ws.headers(), **match(v2["version"])},
        )
    )
    assert active["status"] == "active"
    old = ok(await client.get(f"{PRODUCTS}/{p['id']}/specs/{v1['id']}", headers=ws.headers()))
    assert (old["status"], old["effective_to"]) == ("superseded", "2026-05-31")
    assert old["version"] == v1["version"] + 1
    page = ok(await client.get(f"{PRODUCTS}/{p['id']}/specs?status=active", headers=ws.headers()))
    assert [s["id"] for s in page["items"]] == [v2["id"]]


async def test_a_new_version_must_start_after_the_one_in_force(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    await spec(client, ws, p["id"], effective_from="2026-06-01")
    v2 = await spec(client, ws, p["id"], activate=False, effective_from="2026-06-01")
    r = await client.patch(
        f"{PRODUCTS}/{p['id']}/specs/{v2['id']}",
        json={"status": "active"},
        headers={**ws.headers(), **match(v2["version"])},
    )
    assert (r.status_code, code(r)) == (409, "effective_before_current")


async def test_a_version_in_force_is_frozen_except_title_and_notes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    v1 = await spec(client, ws, p["id"])
    url = f"{PRODUCTS}/{p['id']}/specs/{v1['id']}"
    for body in (
        {"parameters": [{"name": "Water", "max_value": "1"}]},
        {"effective_to": "2027-01-01"},
        {"status": "active"},
    ):
        r = await client.patch(url, json=body, headers={**ws.headers(), **match(v1["version"])})
        assert (r.status_code, code(r)) == (409, "spec_frozen"), body
    noted = ok(
        await client.patch(
            url,
            json={"notes": "Agreed with the buyer", "title": "Export grade"},
            headers={**ws.headers(), **match(v1["version"])},
        )
    )
    assert (noted["notes"], noted["title"], noted["version"]) == (
        "Agreed with the buyer",
        "Export grade",
        v1["version"] + 1,
    )


async def test_drafts_change_freely_and_history_names_each_parameter(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    draft = await spec(client, ws, p["id"], activate=False)
    changed = ok(
        await client.patch(
            f"{PRODUCTS}/{p['id']}/specs/{draft['id']}",
            json={"parameters": [{"name": "Water", "max_value": "0.3", "unit": "%"}]},
            headers={**ws.headers(), **match(draft["version"])},
        )
    )
    assert [x["specification"] for x in changed["parameters"]] == ["<= 0.3 %"]
    history = ok(
        await client.get(
            f"/api/v1/audit?subject_type=product&subject_id={p['id']}", headers=ws.headers()
        )
    )
    summaries = [e["summary"] for e in history["items"]]
    assert any("Specification Technical v1" in s and "updated" in s for s in summaries)
    entry = next(e for e in history["items"] if "updated" in (e["summary"] or ""))
    assert f"spec.{draft['id']}.parameters" in entry["changes"]


async def test_effective_dates_in_order(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/specs",
        json={"effective_from": "2026-06-01", "effective_to": "2026-01-01"},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    draft = await spec(client, ws, p["id"], activate=False)
    r = await client.patch(
        f"{PRODUCTS}/{p['id']}/specs/{draft['id']}",
        json={"effective_to": "2025-01-01"},
        headers={**ws.headers(), **match(draft["version"])},
    )
    assert (r.status_code, code(r)) == (422, "effective_order")


async def test_based_on_must_be_the_same_product(client: httpx.AsyncClient, ws: Workspace) -> None:
    a, b = await product(client, ws), await product(client, ws)
    other = await spec(client, ws, b["id"])
    r = await client.post(
        f"{PRODUCTS}/{a['id']}/specs",
        json={"based_on_spec_id": other["id"]},
        headers=ws.headers(),
    )
    assert (r.status_code, code(r)) == (422, "spec_based_on_other_product")


async def test_archive_is_refused_while_inspections_use_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    used = await spec(client, ws, p["id"])
    insp = await inspection(client, ws, p["id"], spec_id=used["id"])
    r = await client.delete(
        f"{PRODUCTS}/{p['id']}/specs/{used['id']}",
        headers={**ws.headers(), **match(used["version"])},
    )
    assert (r.status_code, code(r)) == (409, "has_dependents")
    dependents = r.json()["details"]["dependents"]
    assert dependents[0]["subject_type"] == "inspection"
    assert dependents[0]["refs"] == [insp["ref"]]

    draft = await spec(client, ws, p["id"], activate=False, effective_from="2026-09-01")
    url = f"{PRODUCTS}/{p['id']}/specs/{draft['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    assert (await client.delete(url, headers={**ws.headers(), **match(99)})).status_code == 412
    gone = await client.delete(url, headers={**ws.headers(), **match(draft["version"])})
    assert gone.status_code == 204
    archived = ok(await client.get(url, headers=ws.headers()))
    assert archived["archived_at"] is not None
    listed = ok(await client.get(f"{PRODUCTS}/{p['id']}/specs", headers=ws.headers()))
    assert draft["id"] not in {s["id"] for s in listed["items"]}
    with_archived = ok(
        await client.get(f"{PRODUCTS}/{p['id']}/specs?include_archived=true", headers=ws.headers())
    )
    assert draft["id"] in {s["id"] for s in with_archived["items"]}
    again = await client.patch(
        url, json={"notes": "x"}, headers={**ws.headers(), **match(archived["version"])}
    )
    assert (again.status_code, code(again)) == (409, "subject_archived")


async def test_an_archived_product_takes_no_specification(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    r = await client.delete(f"{PRODUCTS}/{p['id']}", headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    r = await client.post(f"{PRODUCTS}/{p['id']}/specs", json={}, headers=ws.headers())
    assert (r.status_code, code(r)) == (409, "subject_archived")


async def test_permissions_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    v1 = await spec(client, ws, p["id"])
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPS)
    for headers in (viewer, finance):
        assert (await client.get(f"{PRODUCTS}/{p['id']}/specs", headers=headers)).status_code == 200
        r = await client.post(f"{PRODUCTS}/{p['id']}/specs", json={}, headers=headers)
        assert r.status_code == 403
    assert (
        await client.post(f"{PRODUCTS}/{p['id']}/specs", json={}, headers=ops)
    ).status_code == 201
    r = await client.get(f"{PRODUCTS}/{p['id']}/specs?include_archived=true", headers=ops)
    assert r.status_code == 403
    assert (
        await client.get(f"{PRODUCTS}/{p['id']}/specs/{v1['id']}", headers=other_ws.headers())
    ).status_code == 404
    assert (
        await client.get(f"{PRODUCTS}/{p['id']}/specs/{uuid.uuid4()}", headers=ws.headers())
    ).status_code == 404


async def test_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"spec-{uuid.uuid4()}"}
    body = {"parameters": parameters()}
    first = ok(await client.post(f"{PRODUCTS}/{p['id']}/specs", json=body, headers=headers), 201)
    again = ok(await client.post(f"{PRODUCTS}/{p['id']}/specs", json=body, headers=headers), 201)
    assert again["id"] == first["id"]
    page = ok(await client.get(f"{PRODUCTS}/{p['id']}/specs", headers=ws.headers()))
    assert len(page["items"]) == 1


async def test_list_paginates_and_filters_by_grade(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    for grade in ("Technical", "Technical", "Pharma"):
        await client.post(
            f"{PRODUCTS}/{p['id']}/specs", json={"grade": grade}, headers=ws.headers()
        )
    first = ok(await client.get(f"{PRODUCTS}/{p['id']}/specs?limit=2", headers=ws.headers()))
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    rest = ok(
        await client.get(
            f"{PRODUCTS}/{p['id']}/specs?limit=2&cursor={first['next_cursor']}",
            headers=ws.headers(),
        )
    )
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None
    technical = ok(
        await client.get(f"{PRODUCTS}/{p['id']}/specs?grade=technical", headers=ws.headers())
    )
    assert [(s["grade"], s["revision"]) for s in technical["items"]] == [
        ("Technical", 1),
        ("Technical", 2),
    ]
