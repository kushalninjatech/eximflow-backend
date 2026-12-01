"""VGM per container (SHP-12, ADR 0091): validation, the declaration document through compose with
one lineage per container, VGM_SUBMITTED and the VGM requirement."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import text

from app.clients.storage.fake import FakeStorage
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import (
    T0,
    URL,
    booked,
    call,
    container,
    iso,
    stuff,
)
from tests.integration.shipments.helpers import system_ctx

NUM_A, NUM_B = "CSQU3054383", "MSKU1234565"


def method_1(**kw: Any) -> dict[str, Any]:
    return {
        "method": "method_1",
        "verified_gross_mass": "12650",
        "weighed_at": iso(T0),
        "weighing_place": "Synthetic CFS weighbridge",
        "weighing_reference": "WB-0001",
        "signatory": {"name": "Asha Rao", "position": "Logistics manager"},
        **kw,
    }


async def vgm_documents(ws: Workspace, sid: str) -> list[tuple[str, int, bool, str]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            text(
                "SELECT lineage_id::text, version, is_current, doc_number FROM documents"
                " WHERE shipment_id = :sid AND document_type_code = 'VGM'"
                " ORDER BY created_at, version"
            ),
            {"sid": sid},
        )
        return [(r[0], r[1], r[2], r[3]) for r in rows]


async def requirement_status(client: httpx.AsyncClient, ws: Workspace, sid: str) -> str:
    data = await call(client, ws, "GET", f"{URL}/{sid}/requirements")
    return str(next(d for d in data["documents"] if d["document_type_code"] == "VGM")["status"])


async def test_vgm_for_each_container_with_its_own_document(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    a = await container(client, ws, sid, NUM_A)
    b = await container(client, ws, sid, NUM_B)
    await stuff(client, ws, sid, a["id"], line["id"], 400, "10200")
    await stuff(client, ws, sid, b["id"], line["id"], 400, "10200")
    r = await client.post(
        f"{URL}/{sid}/containers/{a['id']}/vgm", json=method_1(), headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    first = r.json()
    decl = first["declaration"]
    assert decl["container_number"] == NUM_A
    assert decl["verified_gross_mass"] == "12650.0000"
    assert decl["signatory_name"] == "Asha Rao"
    assert decl["doc_number"].startswith("VGM/")
    assert first["expected_gross_mass"] == "12400.0000"  # 2 200 tare + 10 200 cargo
    assert first["difference"] == "250.0000"
    assert first["approval_id"]
    # Method 2 for the second container: tare from the container, cargo from its contents.
    r = await client.post(
        f"{URL}/{sid}/containers/{b['id']}/vgm",
        json={
            "method": "method_2",
            "packing_mass": "180",
            "method_approval_reference": "SYN-AUTH-42",
            "signatory": {"name": "Asha Rao"},
            "max_gross_mass": "30480",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    second = r.json()["declaration"]
    assert second["verified_gross_mass"] == "12580.0000"
    assert (second["tare_mass"], second["cargo_mass"]) == ("2200.0000", "10200.0000")
    docs = await vgm_documents(ws, sid)
    assert len(docs) == 2
    assert len({d[0] for d in docs}) == 2  # one lineage per container
    assert all(d[2] for d in docs)
    assert docs[0][3] != docs[1][3]
    html = await call(
        client, ws, "GET", f"/api/v1/generated-documents/{r.json()['generated_document_id']}"
    )
    assert html["document_type_code"] == "VGM"
    # The containers carry their declaration.
    listed = await call(client, ws, "GET", f"{URL}/{sid}/containers")
    by_number = {c["container_number"]: c for c in listed}
    assert by_number[NUM_A]["vgm_weight"] == "12650.0000"
    assert by_number[NUM_A]["vgm_method"] == "method_1"
    assert by_number[NUM_B]["vgm_declaration"]["method_approval_reference"] == "SYN-AUTH-42"
    assert by_number[NUM_B]["cargo_weight"] == "10380.0000"
    # Declaring again for container A is a new version of A's document, same number.
    again = await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{a['id']}/vgm",
        method_1(verified_gross_mass="12640"),
        code=201,
    )
    assert again["declaration"]["doc_number"] == decl["doc_number"]
    docs = await vgm_documents(ws, sid)
    lineage_a = [d for d in docs if d[3] == decl["doc_number"]]
    assert [(d[1], d[2]) for d in lineage_a] == [(1, False), (2, True)]
    # A shipment-wide VGM can't be drafted any more (it would share a lineage).
    r = await client.post(
        "/api/v1/documents/generate", json={"type": "VGM", "shipment_id": sid}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "vgm_per_container"


async def test_vgm_requirement_is_the_least_advanced_container(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    b = await container(client, ws, sid, NUM_B)
    assert await requirement_status(client, ws, sid) == "missing"
    first = await call(
        client, ws, "POST", f"{URL}/{sid}/containers/{a['id']}/vgm", method_1(), code=201
    )
    # Container B has none yet: still missing.
    assert await requirement_status(client, ws, sid) == "missing"
    await call(client, ws, "POST", f"{URL}/{sid}/containers/{b['id']}/vgm", method_1(), code=201)
    assert await requirement_status(client, ws, sid) == "in_review"
    approval = await call(client, ws, "GET", f"/api/v1/approvals/{first['approval_id']}")
    assert approval["status"] == "pending"


async def test_vgm_submitted_once_every_container_is_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    b = await container(client, ws, sid, NUM_B)
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{a['id']}/vgm",
        method_1(submitted_at=iso(T0)),
        code=201,
    )
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    assert not any(m["code"] == "VGM_SUBMITTED" for m in detail["milestones"])
    vgm_cutoff = next(c for c in detail["cutoffs"] if c["kind"] == "vgm")
    assert vgm_cutoff["done"] is False
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{b['id']}/vgm",
        method_1(submitted_at=iso(T0)),
        code=201,
    )
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    submitted = next(m for m in detail["milestones"] if m["code"] == "VGM_SUBMITTED")
    assert submitted["source"] == "system"
    assert next(c for c in detail["cutoffs"] if c["kind"] == "vgm")["done"] is True
    # A submitted VGM keeps its container.
    r = await client.delete(f"{URL}/{sid}/containers/{a['id']}", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["dependents"][0]["subject_type"] == "vgm_declaration"


async def test_vgm_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    url = f"{URL}/{sid}/containers/{a['id']}/vgm"
    cases: list[tuple[dict[str, Any], int, str | None]] = [
        (method_1(verified_gross_mass="2000"), 422, "vgm_not_above_tare"),
        (method_1(verified_gross_mass="31000", max_gross_mass="30480"), 422,
         "vgm_exceeds_max_gross"),
        ({"method": "method_2", "signatory": {"name": "Asha Rao"}}, 422, "vgm_cargo_required"),
        ({"method": "method_2", "verified_gross_mass": "99", "tare_mass": "2200",
          "cargo_mass": "100", "signatory": {"name": "Asha Rao"}}, 422, "vgm_sum_mismatch"),
        (method_1(submitted_at="2099-01-01T00:00:00Z"), 400, None),
        (method_1(verified_gross_mass=None), 422, None),
    ]  # fmt: skip
    for body, status, code in cases:
        r = await client.post(url, json=body, headers=ws.headers())
        assert r.status_code == status, (body, r.text)
        if code:
            assert r.json()["details"]["code"] == code
    bare = await container(client, ws, sid, None, tare_weight=None, weight_unit=None)
    r = await client.post(
        f"{URL}/{sid}/containers/{bare['id']}/vgm", json=method_1(), headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "container_number_required"
    await client.delete(f"{URL}/{sid}/containers/{a['id']}", headers=ws.headers())
    assert (await client.post(url, json=method_1(), headers=ws.headers())).status_code == 409
    missing = f"{URL}/{sid}/containers/01936f1e-0000-7000-8000-000000000000/vgm"
    assert (await client.post(missing, json=method_1(), headers=ws.headers())).status_code == 404
    r = await client.post(url, json=method_1(), headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 412


async def test_vgm_needs_a_booking(client: httpx.AsyncClient, ws: Workspace) -> None:
    from tests.integration.execution.conftest import add_line, make_shipment

    s = await make_shipment(client, ws)
    await add_line(client, ws, s["id"])
    c = await container(client, ws, s["id"], NUM_A)
    r = await client.post(
        f"{URL}/{s['id']}/containers/{c['id']}/vgm", json=method_1(), headers=ws.headers()
    )
    assert r.status_code == 409  # compose: the VGM declaration needs the booking


async def test_vgm_in_pounds_is_converted_onto_the_container(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    out = await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{a['id']}/vgm",
        method_1(verified_gross_mass="27000", mass_unit="LBR"),
        code=201,
    )
    assert out["declaration"]["mass_unit"] == "LBR"
    listed = await call(client, ws, "GET", f"{URL}/{sid}/containers")
    assert listed[0]["weight_unit"] == "KGM"
    assert listed[0]["vgm_weight"] == "12246.9940"


async def test_idempotent_declaration(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    url = f"{URL}/{sid}/containers/{a['id']}/vgm"
    headers = {**ws.headers(), "Idempotency-Key": "vgm-a-1"}
    one = await client.post(url, json=method_1(), headers=headers)
    two = await client.post(url, json=method_1(), headers=headers)
    assert one.status_code == two.status_code == 201
    assert one.json()["declaration"]["id"] == two.json()["declaration"]["id"]
    assert two.headers["etag"] == one.headers["etag"]
    assert len(await vgm_documents(ws, sid)) == 1


async def test_an_unsent_vgm_goes_with_its_container(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    await call(client, ws, "POST", f"{URL}/{sid}/containers/{a['id']}/vgm", method_1(), code=201)
    r = await client.delete(f"{URL}/{sid}/containers/{a['id']}", headers=ws.headers())
    assert r.status_code == 204, r.text
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        current = (
            await s.execute(
                text(
                    "SELECT is_current, superseded_at FROM vgm_declarations WHERE container_id = :c"
                ),
                {"c": a["id"]},
            )
        ).one()
    assert current[0] is False
    assert current[1] is not None
    # Its number can be declared again on a new container.
    again = await container(client, ws, sid, NUM_A)
    await call(
        client, ws, "POST", f"{URL}/{sid}/containers/{again['id']}/vgm", method_1(), code=201
    )


async def test_vgm_submitted_after_a_planned_one(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/milestones",
        {"code": "VGM_SUBMITTED", "planned_at": iso(T0)},
    )
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{a['id']}/vgm",
        method_1(submitted_at=iso(T0)),
        code=201,
    )
    milestones = await call(client, ws, "GET", f"{URL}/{sid}/milestones")
    vgm = next(m for m in milestones if m["code"] == "VGM_SUBMITTED")
    assert vgm["actual_at"] is not None
    assert vgm["revisions"][0]["source"] == "system"
    # Already done: declaring again doesn't record it twice.
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/containers/{a['id']}/vgm",
        method_1(submitted_at=iso(T0), verified_gross_mass="12700"),
        code=201,
    )
    milestones = await call(client, ws, "GET", f"{URL}/{sid}/milestones")
    assert len(next(m for m in milestones if m["code"] == "VGM_SUBMITTED")["revisions"]) == 1


async def test_a_revised_vgm_document_keeps_its_container(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Revising a finalised per-container VGM (documents-messages' revise, ADR 0095) re-renders
    the same container's declaration, in the same lineage and number (ADR 0091)."""
    w = await booked(client, ws)
    sid = w["id"]
    a = await container(client, ws, sid, NUM_A)
    await container(client, ws, sid, NUM_B)
    out = await call(
        client, ws, "POST", f"{URL}/{sid}/containers/{a['id']}/vgm", method_1(), code=201
    )
    await call(client, ws, "POST", f"/api/v1/documents/{out['document_id']}/finalize")
    revised = await call(
        client,
        ws,
        "POST",
        f"/api/v1/documents/{out['document_id']}/revise",
        {"reason": "Weighbridge ticket number corrected"},
        code=201,
    )
    assert revised["document"]["doc_number"] == out["declaration"]["doc_number"]
    gen = revised["generated_document"]
    r = await client.get(f"/api/v1/generated-documents/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200
    assert 'data-field="vgm.container_number"' in r.text
    assert NUM_A in r.text
    assert NUM_B not in r.text
    docs = await vgm_documents(ws, sid)
    assert len({d[0] for d in docs}) == 1
    assert [d[1] for d in docs] == [1, 2]
