"""Tenant isolation for outside people (ADR 0410, hard rule 1): another workspace can't list,
read, change, archive or re-invite them, can't point at this workspace's parties or records, and
row-level security hides both tables from it at the database."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from app.models.external_user import ExternalAccessGrant, ExternalUser
from tests.integration.conftest import Workspace
from tests.integration.portals.support import (
    URL,
    auth_items,
    cast,
    invite_body,
    match,
    selected,
    shipment,
    system_ctx,
)
from tests.integration.sales.support import ok, problem


async def test_ac6_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    c = await cast(client, ws)
    exp = await shipment(client, ws, c.buyer, cha_id=c.cha)
    person = await ok(
        await client.post(
            URL, json=invite_body(c.cha, access=selected([exp])), headers=ws.headers()
        ),
        201,
    )
    item = f"{URL}/{person['id']}"
    theirs = other_ws.headers()

    listed = await ok(await client.get(URL, headers=theirs))
    assert listed["items"] == []
    problem(await client.get(item, headers=theirs), 404, "external_user_not_found")
    r = await client.patch(item, json={"name": "Taken over"}, headers={**theirs, **match(1)})
    problem(r, 404, "external_user_not_found")
    problem(
        await client.delete(item, headers={**theirs, **match(1)}), 404, "external_user_not_found"
    )
    r = await client.post(f"{item}/resend-invite", headers=theirs)
    problem(r, 404, "external_user_not_found")

    # The other workspace can't use this one's party or shipment.
    r = await client.post(URL, json=invite_body(c.cha), headers=theirs)
    problem(r, 404, "party_not_found")
    own = await cast(client, other_ws)
    r = await client.post(URL, json=invite_body(own.cha, access=selected([exp])), headers=theirs)
    problem(r, 422, "access_record_not_found")
    # The same address may be invited in another workspace (one row each).
    r = await client.post(URL, json=invite_body(own.cha, email=person["email"]), headers=theirs)
    assert r.status_code == 201, r.text
    assert len(await auth_items(other_ws)) == 1

    # Untouched here.
    mine = await ok(await client.get(item, headers=ws.headers()))
    assert (mine["name"], mine["version"], mine["archived_at"]) == (person["name"], 1, None)

    # At the database: the other tenant's session sees neither table's rows and can't write them.
    async with tenant_session(system_ctx(other_ws), other_ws.sessions) as s:
        assert (
            await s.execute(select(ExternalUser).where(ExternalUser.id == uuid.UUID(person["id"])))
        ).first() is None
        grants = select(ExternalAccessGrant).where(
            ExternalAccessGrant.external_user_id == uuid.UUID(person["id"])
        )
        assert (await s.execute(grants)).first() is None
    with pytest.raises(DBAPIError, match="row-level security"):  # noqa: PT012 - needs the session
        async with tenant_session(system_ctx(other_ws), other_ws.sessions) as s:
            s.add(
                ExternalAccessGrant(
                    tenant_id=ws.tenant_id,
                    external_user_id=uuid.UUID(person["id"]),
                    subject_type="shipment",
                    subject_id=uuid.UUID(exp),
                )
            )
            await s.flush()
