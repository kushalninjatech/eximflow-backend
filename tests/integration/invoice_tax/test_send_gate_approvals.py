"""The e-invoice send gate on approvals (#496, ADR 0453): an automation's message that carries a
gated commercial invoice is flagged and always waits for a person (G3); approving it refuses until
the reference is recorded, also when the approver adds the document in an edit (G2), and nothing
changes on a refusal. Synthetic data."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core import copy
from app.core.approval_constants import ActionType, ApprovalRoute, AutomationKey, RouteReason
from app.schemas.approval import ProposalOutcome
from tests.integration.approvals.conftest import (
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
)
from tests.integration.conftest import Workspace
from tests.integration.invoice_tax.send_gate_support import (
    API,
    CODE,
    World,
    app,
    assert_refusal,
    count,
    gated_world,
    ok,
    record_irn,
    upload,
)

__all__ = ["app"]  # the fakes fixture (send_gate_support)


def _payload(attachments: list[str]) -> dict[str, Any]:
    return {
        "subject": "Commercial invoice for your shipment",
        "body": "Hi Ravi, please find the commercial invoice attached. Thanks.",
        "attachments": attachments,
    }


async def _propose(
    ws: Workspace,
    w: World,
    *,
    action: ActionType = ActionType.SEND_DOCUMENT,
    automation: AutomationKey = AutomationKey.DOCUMENT_DRAFTING,
    attachments: list[str] | None = None,
) -> ProposalOutcome:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return await propose(
        ws,
        proposal(
            r,
            automation=automation,
            action_type=action,
            summary="Commercial invoice to the forwarder",
            payload=_payload([w.ci["id"]] if attachments is None else attachments),
        ),
    )


async def _proposed(
    ws: Workspace,
    w: World,
    *,
    action: ActionType = ActionType.SEND_DOCUMENT,
    automation: AutomationKey = AutomationKey.DOCUMENT_DRAFTING,
    attachments: list[str] | None = None,
) -> uuid.UUID:
    outcome = await _propose(ws, w, action=action, automation=automation, attachments=attachments)
    return outcome.approval.id


async def _outbox_for(ws: Workspace, approval_id: uuid.UUID) -> int:
    return await count(ws, "SELECT count(*) FROM outbox WHERE approval_id = :id", id=approval_id)


async def _read(client: httpx.AsyncClient, ws: Workspace, approval_id: uuid.UUID) -> dict[str, Any]:
    return ok(await client.get(f"{API}/approvals/{approval_id}", headers=ws.headers()))


async def _approve(
    client: httpx.AsyncClient, ws: Workspace, approval_id: uuid.UUID, body: dict[str, Any]
) -> httpx.Response:
    return await client.post(
        f"{API}/approvals/{approval_id}/approve", json=body, headers=ws.headers()
    )


async def test_ac5a_proposal_is_flagged_and_never_automatic(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    # SEND_DOCUMENT has no autonomy gate (it is never automatic anyway), so the "only the flag
    # holds it back" proof uses the pair that may run on its own: a follow-up to a regular
    # forwarder, with an act-then-tell policy (automatic, with an undo window).
    await set_policy(ws, automation=AutomationKey.FOLLOW_UPS, action_type=ActionType.SEND_REMINDER)
    reminder = {"action": ActionType.SEND_REMINDER, "automation": AutomationKey.FOLLOW_UPS}
    bl = await upload(client, ws, w.shipment["id"], "BL")

    # The same follow-up carrying the BL instead of the CI goes out on its own.
    plain = await _propose(ws, w, attachments=[bl["id"]], **reminder)
    assert plain.route is ApprovalRoute.AUTO_WITH_UNDO, plain.route_reason
    assert plain.approval.status == "approved"
    assert plain.approval.risk_flags == []
    assert await _outbox_for(ws, plain.approval.id) == 1

    # Carrying the CI: the flag is the only difference, and it holds the message for a person.
    held = await _propose(ws, w, **reminder)
    assert held.route is ApprovalRoute.REQUIRE_APPROVAL
    assert held.route_reason is RouteReason.RISK_FLAGS
    assert held.approval.risk_flags == [CODE]
    assert await _outbox_for(ws, held.approval.id) == 0

    # A document-drafting SEND_DOCUMENT with the CI: pending, flagged, labelled, nothing queued.
    approval_id = await _proposed(ws, w)
    read = await _read(client, ws, approval_id)
    assert read["status"] == "pending"
    assert CODE in read["risk_flags"]
    assert read["route"] == "require_approval"
    assert read["route_reason"] == "risk_flags"
    assert copy.SCAN_FINDING_LABELS[CODE] in read["risk_labels"]
    assert await _outbox_for(ws, approval_id) == 0


async def test_ac5b_c_approve_waits_for_the_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    approval_id = await _proposed(ws, w)
    before = await _read(client, ws, approval_id)

    assert_refusal(await _approve(client, ws, approval_id, {}), w, [w.ci["id"]])
    after = await _read(client, ws, approval_id)
    assert (after["status"], after["version"]) == ("pending", before["version"])
    assert await _outbox_for(ws, approval_id) == 0

    ok(await record_irn(client, ws, w.invoice["id"]))
    approved = ok(await _approve(client, ws, approval_id, {}))
    assert approved["status"] == "approved"
    assert await _outbox_for(ws, approval_id) == 1


async def test_ac5d_an_edit_cannot_add_the_ci(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await gated_world(client, ws)
    approval_id = await _proposed(
        ws,
        w,
        action=ActionType.SEND_MESSAGE,
        automation=AutomationKey.FOLLOW_UPS,
        attachments=[],
    )
    before = await _read(client, ws, approval_id)
    assert before["status"] == "pending"
    assert CODE not in before["risk_flags"]

    r = await _approve(client, ws, approval_id, {"edits": {"attachments": [w.ci["id"]]}})
    assert_refusal(r, w, [w.ci["id"]])
    after = await _read(client, ws, approval_id)
    assert (after["status"], after["version"]) == ("pending", before["version"])
    assert await _outbox_for(ws, approval_id) == 0


async def test_ac5d_a_superseded_ci_is_still_the_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """An earlier version of the CI prints the same invoice number: proposing it is flagged,
    approving a proposal whose CI was replaced afterwards refuses, and so does adding the earlier
    version in an edit (#496 review)."""
    w = await gated_world(client, ws)
    approval_id = await _proposed(ws, w)  # proposed with the CI as it was then
    # A new upload of the CI on the shipment is its next version: w.ci is now superseded.
    current = await upload(client, ws, w.shipment["id"], "CI")
    assert current["id"] != w.ci["id"]
    old = ok(await client.get(f"{API}/documents/{w.ci['id']}", headers=ws.headers()))
    assert old["is_current"] is False

    before = await _read(client, ws, approval_id)
    assert_refusal(await _approve(client, ws, approval_id, {}), w, [w.ci["id"]])
    after = await _read(client, ws, approval_id)
    assert (after["status"], after["version"]) == ("pending", before["version"])
    assert await _outbox_for(ws, approval_id) == 0

    # Proposed with the superseded version: flagged all the same.
    stale = await _read(client, ws, await _proposed(ws, w))
    assert CODE in stale["risk_flags"]

    # Added in an edit: refused, nothing changes.
    edited = await _proposed(
        ws,
        w,
        action=ActionType.SEND_MESSAGE,
        automation=AutomationKey.FOLLOW_UPS,
        attachments=[],
    )
    was = await _read(client, ws, edited)
    r = await _approve(client, ws, edited, {"edits": {"attachments": [w.ci["id"]]}})
    assert_refusal(r, w, [w.ci["id"]])
    now = await _read(client, ws, edited)
    assert (now["status"], now["version"]) == ("pending", was["version"])
    assert await _outbox_for(ws, edited) == 0
