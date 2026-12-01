"""Records are archived, not deleted: DELETE archives, 409 lists the open work that still uses the
record (across modules), lists hide archived records (admins can include them), restore."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import (
    API,
    ctx_for,
    ok,
    party,
    product,
    quotation,
    rows,
    shipment,
)
from tests.integration.rules.helpers import custom_pack

pytestmark = pytest.mark.asyncio


def _match(record: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'W/"{record["version"]}"'}


async def _sql(ws: Workspace, sql: str, **params: Any) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(text(sql), params)


async def test_party_with_open_work_is_not_archived_and_the_409_lists_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws, "Busy Synthetic Buyer")
    q = await quotation(client, ws, p["id"])
    s = await shipment(client, ws, p["id"])
    r = await client.delete(f"{API}/parties/{p['id']}", headers={**ws.headers(), **_match(p)})
    assert r.status_code == 409
    body = r.json()
    assert body["details"]["code"] == "has_dependents"
    blockers = {d["subject_type"]: d for d in body["details"]["dependents"]}
    assert set(blockers) == {"quotation", "shipment"}
    assert blockers["quotation"] == {
        "subject_type": "quotation",
        "label": "Quotation",
        "count": 1,
        "refs": [q["ref"]],
    }
    assert blockers["shipment"]["refs"] == [s["ref"]]
    # Finished or cancelled work no longer blocks.
    await _sql(
        ws, "UPDATE quotations SET status = 'rejected' WHERE id = :id", id=uuid.UUID(q["id"])
    )
    await _sql(ws, "UPDATE shipments SET archived_at = now() WHERE id = :id", id=uuid.UUID(s["id"]))
    r = await client.delete(f"{API}/parties/{p['id']}", headers={**ws.headers(), **_match(p)})
    assert r.status_code == 204, r.text
    # Still readable by id (records that used it link here), hidden from lists.
    got = await ok(await client.get(f"{API}/parties/{p['id']}", headers=ws.headers()))
    assert got["archived_at"] is not None
    listed = await ok(await client.get(f"{API}/parties", headers=ws.headers()))
    assert p["id"] not in {x["id"] for x in listed["items"]}
    with_archived = await ok(
        await client.get(
            f"{API}/parties", params={"include_archived": "true"}, headers=ws.headers()
        )
    )
    assert p["id"] in {x["id"] for x in with_archived["items"]}
    # Writes to an archived party, or to its contacts, addresses and record sub-resources, are
    # refused until it is restored (409, ADR 0074 §4).
    writes = [
        ("PATCH", f"{API}/parties/{p['id']}", {"notes": "x"}),
        ("DELETE", f"{API}/parties/{p['id']}", None),
        (
            "POST",
            f"{API}/parties/{p['id']}/contacts",
            {"name": "Late Contact", "email": "late@example.test"},
        ),
        (
            "POST",
            f"{API}/parties/{p['id']}/addresses",
            {"kind": "billing", "line1": "1 Synthetic Way", "city": "Hamburg", "country": "DE"},
        ),
        (
            "POST",
            f"{API}/tasks",
            {"subject_type": "party", "subject_id": p["id"], "title": "Too late"},
        ),
    ]
    for method, url, body in writes:
        r = await client.request(method, url, json=body, headers={**ws.headers(), **_match(got)})
        assert r.status_code == 409, (method, url, r.text)
        assert r.json()["details"]["code"] == "subject_archived", (method, url)
    # Reading its sub-resources still works.
    assert (
        await client.get(f"{API}/parties/{p['id']}/contacts", headers=ws.headers())
    ).status_code == 200
    audit = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert audit["items"][0]["action"] == "archive"
    assert audit["items"][0]["diffs"][0]["field"] == "archived_at"


async def test_only_admins_include_or_restore_archived_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    assert (
        await client.delete(f"{API}/parties/{p['id']}", headers={**ws.headers(), **_match(p)})
    ).status_code == 204
    ops = await ws.add_member(Role.OPS)
    r = await client.get(f"{API}/parties", params={"include_archived": "true"}, headers=ops)
    assert r.status_code == 403
    assert (await client.post(f"{API}/parties/{p['id']}/restore", headers=ops)).status_code == 403
    admin = await ws.add_member(Role.ADMIN)
    back = await ok(await client.post(f"{API}/parties/{p['id']}/restore", headers=admin))
    assert back["archived_at"] is None
    r = await client.post(f"{API}/parties/{p['id']}/restore", headers=admin)
    assert r.status_code == 400
    events = await rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY created_at",
        id=uuid.UUID(p["id"]),
    )
    assert [e[0] for e in events][-2:] == ["party.archived", "party.restored"]


async def test_product_on_an_open_quotation_is_not_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    prod = await product(client, ws)
    q = await quotation(client, ws, p["id"], prod["id"])
    r = await client.delete(
        f"{API}/products/{prod['id']}", headers={**ws.headers(), **_match(prod)}
    )
    assert r.status_code == 409
    [blocker] = r.json()["details"]["dependents"]
    assert (blocker["subject_type"], blocker["refs"]) == ("quotation", [q["ref"]])
    await _sql(ws, "UPDATE quotations SET status = 'expired' WHERE id = :id", id=uuid.UUID(q["id"]))
    r = await client.delete(
        f"{API}/products/{prod['id']}", headers={**ws.headers(), **_match(prod)}
    )
    assert r.status_code == 204
    # Readable by id, not writable until restored.
    archived = await ok(await client.get(f"{API}/products/{prod['id']}", headers=ws.headers()))
    assert archived["archived_at"] is not None
    r = await client.patch(
        f"{API}/products/{prod['id']}",
        json={"name": "Renamed"},
        headers={**ws.headers(), **_match(archived)},
    )
    assert (r.status_code, r.json()["details"]["code"]) == (409, "subject_archived")
    # The SKU is free again; restoring the old product while it's taken is a conflict.
    taken = await product(client, ws, prod["sku"])
    r = await client.post(f"{API}/products/{prod['id']}/restore", headers=ws.headers())
    assert r.status_code == 409
    await client.delete(f"{API}/products/{taken['id']}", headers={**ws.headers(), **_match(taken)})
    back = await ok(await client.post(f"{API}/products/{prod['id']}/restore", headers=ws.headers()))
    assert back["archived_at"] is None
    assert back["version"] == prod["version"] + 2


async def test_contacts_and_addresses_are_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    c = await ok(
        await client.post(
            f"{API}/parties/{p['id']}/contacts",
            json={"name": "Synthetic Contact", "email": "c@example.test", "is_primary": True},
            headers=ws.headers(),
        ),
        201,
    )
    a = await ok(
        await client.post(
            f"{API}/parties/{p['id']}/addresses",
            json={
                "kind": "billing",
                "line1": "1 Synthetic Way",
                "city": "Hamburg",
                "country": "DE",
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert (
        await client.delete(f"{API}/parties/{p['id']}/contacts/{c['id']}", headers=ws.headers())
    ).status_code == 204
    assert (
        await client.delete(f"{API}/parties/{p['id']}/addresses/{a['id']}", headers=ws.headers())
    ).status_code == 204
    detail = await ok(await client.get(f"{API}/parties/{p['id']}", headers=ws.headers()))
    assert detail["contacts"] == []
    assert detail["addresses"] == []
    still_there = await rows(
        ws,
        "SELECT archived_at IS NOT NULL FROM party_addresses WHERE id = :id",
        id=uuid.UUID(a["id"]),
    )
    assert still_there == [(True,)]
    back = await ok(
        await client.post(
            f"{API}/parties/{p['id']}/contacts/{c['id']}/restore", headers=ws.headers()
        )
    )
    assert back["archived_at"] is None
    # It was the primary contact; archiving cleared that, so restoring doesn't make two.
    assert back["is_primary"] is False
    assert (
        await client.post(
            f"{API}/parties/{p['id']}/contacts/{c['id']}/restore", headers=ws.headers()
        )
    ).status_code == 404
    # Restoring is for workspace admins, like every restore.
    ops = await ws.add_member(Role.OPS)
    r = await client.delete(f"{API}/parties/{p['id']}/contacts/{c['id']}", headers=ops)
    assert r.status_code == 204
    r = await client.post(f"{API}/parties/{p['id']}/contacts/{c['id']}/restore", headers=ops)
    assert r.status_code == 403


async def test_rule_packs_templates_and_saved_views_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pack = await ok(
        await client.post(
            f"{API}/rule-packs", json=custom_pack(code="TENANT-ARCH"), headers=ws.headers()
        ),
        201,
    )
    r = await client.delete(
        f"{API}/rule-packs/{pack['id']}", headers={**ws.headers(), **_match(pack)}
    )
    assert r.status_code == 204
    restored = await ok(
        await client.post(f"{API}/rule-packs/{pack['id']}/restore", headers=ws.headers())
    )
    assert restored["status"] == "active"
    assert restored["archived_at"] is None

    template = await ok(
        await client.post(
            f"{API}/document-templates",
            json={"document_type_code": "VGM", "name": "Ours", "source": "<p>{{ doc.number }}</p>"},
            headers=ws.headers(),
        ),
        201,
    )
    r = await client.delete(
        f"{API}/document-templates/{template['id']}", headers={**ws.headers(), **_match(template)}
    )
    assert r.status_code == 204
    back = await ok(
        await client.post(
            f"{API}/document-templates/{template['id']}/restore", headers=ws.headers()
        )
    )
    assert back["archived_at"] is None

    view = await ok(
        await client.post(
            f"{API}/saved-views", json={"page": "shipments", "name": "Mine"}, headers=ws.headers()
        ),
        201,
    )
    r = await client.delete(
        f"{API}/saved-views/{view['id']}", headers={**ws.headers(), **_match(view)}
    )
    assert r.status_code == 204
    listed = await ok(await client.get(f"{API}/saved-views", headers=ws.headers()))
    assert view["id"] not in {v["id"] for v in listed}
    kept = await rows(
        ws,
        "SELECT archived_at IS NOT NULL FROM saved_views WHERE id = :id",
        id=uuid.UUID(view["id"]),
    )
    assert kept == [(True,)]
