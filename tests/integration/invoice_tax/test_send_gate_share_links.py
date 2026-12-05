"""The e-invoice share gate (#496, ADR 0453, G4): a share link that would expose the commercial
invoice of an invoice lacking its e-invoice reference is refused (a document set naming the CI, or
the whole shipment); nothing is written on a refusal; the BL alone is shared; recording the
reference lifts it; existing permission refusals answer first. Synthetic data."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.invoice_tax.send_gate_support import (
    SHARE_LINKS,
    World,
    app,
    assert_refusal,
    footprint,
    gated_world,
    ok,
    record_irn,
    upload,
)
from tests.integration.platform_access.support import SALES_NO_COSTS, create_role, member_with_role

__all__ = ["app"]  # the fakes fixture (send_gate_support)


def _link(w: World, document_ids: list[str] | None = None, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "subject_type": "document_set" if document_ids else "shipment",
        "shipment_id": w.shipment["id"],
        "recipient_name": "Rahul (Seaways CHA)",
        "recipient_email": "rahul@seaways.example",
        "allow_download": False,
        "show_commercial": False,
        "expires_at": (clock.now() + timedelta(days=13)).isoformat(),
        **kw,
    }
    if document_ids:
        body["document_ids"] = document_ids
    return body


async def _create(
    client: httpx.AsyncClient,
    ws: Workspace,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(SHARE_LINKS, json=body, headers=headers or ws.headers())


async def test_ac6_a_document_set_naming_the_ci_is_refused_until_recorded(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    before = await footprint(ws)
    assert_refusal(await _create(client, ws, _link(w, [w.ci["id"]])), w, [w.ci["id"]])
    assert await footprint(ws) == before
    assert before["share_links"] == 0

    ok(await record_irn(client, ws, w.invoice["id"]))
    created = ok(await _create(client, ws, _link(w, [w.ci["id"]])), 201)
    assert created["document_ids"] == [w.ci["id"]]


async def test_ac6_b_a_whole_shipment_link_is_refused_until_recorded(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    # A new upload of the CI is its next version: the link would show the current one only.
    current = await upload(client, ws, w.shipment["id"], "CI")
    assert current["id"] != w.ci["id"]
    before = await footprint(ws)
    assert_refusal(await _create(client, ws, _link(w)), w, [current["id"]])
    assert await footprint(ws) == before

    ok(await record_irn(client, ws, w.invoice["id"]))
    created = ok(await _create(client, ws, _link(w)), 201)
    assert created["subject_type"] == "shipment"


async def test_ac6_c_a_document_set_with_only_the_bl_is_shared(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    bl = await upload(client, ws, w.shipment["id"], "BL")
    ok(await _create(client, ws, _link(w, [bl["id"]])), 201)
    # The BL and the CI together are refused, naming only the CI.
    r = await _create(client, ws, _link(w, [bl["id"], w.ci["id"]]))
    assert_refusal(r, w, [w.ci["id"]])


async def test_ac6_d_out_of_scope_shipment_links_are_not_gated(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws, in_scope=False)
    ok(await _create(client, ws, _link(w)), 201)
    ok(await _create(client, ws, _link(w, [w.ci["id"]])), 201)


async def test_ac6_e_permission_answers_before_the_gate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    sees_costs = {**SALES_NO_COSTS, "name": "Sales who sees costs", "hidden_fields": []}
    no_approver = await member_with_role(client, ws, await create_role(client, ws, sees_costs))
    before = await footprint(ws)
    r = await _create(client, ws, _link(w, allow_download=True), headers=no_approver)
    assert r.status_code == 403, r.text
    assert r.json()["details"]["code"] == "share_link_needs_approver"
    assert await footprint(ws) == before
    # Without the download, the same member reaches the gate.
    assert_refusal(await _create(client, ws, _link(w), headers=no_approver), w, [w.ci["id"]])


async def test_ac6_a_a_superseded_ci_is_still_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A document-set link naming an earlier version of the CI (it prints the same invoice
    number) is refused like the current one (#496 review)."""
    w = await gated_world(client, ws)
    current = await upload(client, ws, w.shipment["id"], "CI")
    assert current["id"] != w.ci["id"]
    before = await footprint(ws)
    assert_refusal(await _create(client, ws, _link(w, [w.ci["id"]])), w, [w.ci["id"]])
    assert await footprint(ws) == before
