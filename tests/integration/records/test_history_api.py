"""History (W-06): one record's field-level changes for whoever may read it; the workspace log
for audit:read only."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ok, party, shipment

pytestmark = pytest.mark.asyncio
URL = f"{API}/audit"


async def test_a_records_history_has_old_and_new_values(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws, "Before Synthetic")
    r = await client.patch(
        f"{API}/parties/{p['id']}",
        json={"legal_name": "After Synthetic", "payment_terms_days": 30},
        headers={**ws.headers(), "If-Match": f'W/"{p["version"]}"'},
    )
    await ok(r)
    contact = await ok(
        await client.post(
            f"{API}/parties/{p['id']}/contacts",
            json={"name": "Synthetic Person", "email": "p@example.test"},
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{API}/parties/{p['id']}/contacts/{contact['id']}",
            json={"phone": "+4915100000009"},
            headers=ws.headers(),
        )
    )
    ops = await ws.add_member(Role.OPS)
    history = await ok(
        await client.get(URL, params={"subject_type": "party", "subject_id": p["id"]}, headers=ops)
    )
    entries = history["items"]
    assert [e["action"] for e in entries] == ["update", "update", "update", "create"]
    phone = entries[0]["diffs"]
    assert phone == [
        {
            "field": f"contact.{contact['id']}.phone",
            "label": "Phone",
            "old": None,
            "new": "+4915100000009",
            "masked": False,
        }
    ]
    renamed = {d["field"]: d for d in entries[2]["diffs"]}
    assert renamed["legal_name"]["old"] == "Before Synthetic"
    assert renamed["legal_name"]["new"] == "After Synthetic"
    assert renamed["payment_terms_days"]["new"] == 30
    created = {d["field"]: d for d in entries[3]["diffs"]}
    assert created["legal_name"]["old"] is None
    assert created["legal_name"]["new"] == "Before Synthetic"


async def test_workspace_log_needs_audit_read_but_record_history_does_not(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(URL, headers=viewer)).status_code == 403
    assert (await client.get(URL, headers=ws.headers())).status_code == 200
    r = await client.get(
        URL, params={"subject_type": "shipment", "subject_id": s["id"]}, headers=viewer
    )
    assert r.status_code == 200
    assert r.json()["items"]
    # A kind of record the role can't read stays closed.
    r = await client.get(
        URL, params={"subject_type": "invoice", "subject_id": str(uuid.uuid4())}, headers=viewer
    )
    assert r.status_code == 403
    # A subject kind outside the registry falls back to audit:read.
    r = await client.get(
        URL, params={"subject_type": "outbox", "subject_id": str(uuid.uuid4())}, headers=viewer
    )
    assert r.status_code == 403
