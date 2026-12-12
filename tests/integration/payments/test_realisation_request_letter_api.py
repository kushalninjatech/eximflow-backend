"""The letter to the bank about a realisation request (#291, ADR 0375, RLS-05): drafted from the
request through the document engine, finalised like any generated document, proposed for sending
through an approval, and the request becomes `sent` when the outbox delivers it (post-send hook,
ADR 0750). Synthetic data."""

from __future__ import annotations

import html as html_lib
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import Role
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import get, rows, scalar
from tests.integration.payments.support import API, NOW, if_match, ok, party
from tests.integration.payments.test_realisation_requests_api import (
    LATER,
    URL,
    _create,
    _name_bill,
    _outbox,
    _patch,
    _receivable,
)

GENERATED = f"{API}/generated-documents"
DOCS = f"{API}/documents"
APPROVALS = f"{API}/approvals"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- builders


async def _extension(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    a = await _receivable(client, ws, paid="400.00")
    b = await _receivable(client, ws, paid="250.00")
    await _name_bill(ws, a["records"][0], "SB 1234567")
    await _name_bill(ws, b["records"][0], "SB 1234568")
    return await _create(
        client,
        ws,
        {
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"], b["invoice"]["id"]],
            "realisation_ids": [a["records"][0], b["records"][0]],
            "requested_date": LATER,
        },
    )


async def _letter(
    client: httpx.AsyncClient, ws: Workspace, req: dict[str, Any], *, code: int = 200
) -> dict[str, Any]:
    return ok(await client.post(f"{URL}/{req['id']}/letter", headers=ws.headers()), code)


async def _generated(
    client: httpx.AsyncClient, ws: Workspace, req: dict[str, Any]
) -> dict[str, Any]:
    """The generated document the request's letter points at."""
    page = await get(client, f"{GENERATED}?type=REALISATION_REQUEST", ws.headers())
    return next(g for g in page["items"] if g["document_id"] == req["letter_document_id"])


async def _html(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def _finalise(client: httpx.AsyncClient, ws: Workspace, req: dict[str, Any]) -> None:
    r = await client.post(f"{DOCS}/{req['letter_document_id']}/finalize", headers=ws.headers())
    assert r.status_code == 200, r.text


async def _bank(
    client: httpx.AsyncClient, ws: Workspace, roles: list[str] | None = None
) -> dict[str, Any]:
    pid = await party(client, ws, "Synthetic AD Bank", roles or ["bank"], country="IN")
    r = await client.get(f"{API}/parties/{pid}/contacts", headers=ws.headers())
    assert r.status_code == 200, r.text
    return {"party": pid, "contact": r.json()[0]["id"]}


async def _send(
    client: httpx.AsyncClient,
    ws: Workspace,
    req: dict[str, Any],
    bank: dict[str, Any],
    *,
    code: int = 202,
    version: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    body = {"bank_party_id": bank["party"], "contact_ids": [bank["contact"]], **extra}
    r = await client.post(
        f"{URL}/{req['id']}/send",
        json=body,
        headers=if_match(ws.headers(), req["version"] if version is None else version),
    )
    return ok(r, code)


async def _sendable(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """A request with its letter drafted and finalised, and the bank to send it to."""
    req = await _letter(client, ws, await _extension(client, ws))
    await _finalise(client, ws, req)
    return req


async def _events(ws: Workspace, subject_id: str) -> list[str]:
    found = await rows(
        ws, "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY id", id=subject_id
    )
    return [r[0] for r in found]


def _dispatcher(ws: Workspace, sender: FakeMessagingSender) -> OutboxDispatcher:
    return OutboxDispatcher.on_sessions(ws.sessions, sender, MemoryRateLimiter())


# ---------------------------------------------------------------- AC1: drafting the letter


async def test_the_letter_is_a_draft_document_with_every_ref_amount_and_the_reason(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _extension(client, ws)
    assert req["letter_document_id"] is None
    drafted = await _letter(client, ws, req)
    assert drafted["letter_document_id"] is not None
    assert drafted["status"] == "draft"
    assert drafted["version"] == req["version"] + 1
    gen = await _generated(client, ws, drafted)
    assert gen["document_type_code"] == "REALISATION_REQUEST"
    assert gen["document_type_name"] == "Letter to the bank: realisation request"
    assert gen["realisation_request_id"] == req["id"]
    assert gen["status"] == "proposed"
    assert gen["doc_number"].startswith("RRL/")
    out = await _html(client, ws, gen)
    assert "Request for extension of the realisation period" in out
    for ref in drafted["declaration_refs"]:
        assert ref in out
    assert {"SB 1234567", "SB 1234568"} <= set(drafted["declaration_refs"])
    for invoice in drafted["invoices"]:
        assert invoice["invoice_ref"] in out
    assert "Buyer's bank delayed under an LC discrepancy (synthetic)" in out
    assert LATER in out
    assert "USD 1,350.00" in out  # what the invoices still owed
    assert "Request to the AD bank citing the reasons for the delay" in out  # the IN rule
    assert "agent" not in out.lower()
    doc = await get(client, f"{API}/documents/{drafted['letter_document_id']}", ws.headers())
    assert doc["source"] == "generated"
    assert doc["document_type_code"] == "REALISATION_REQUEST"
    assert "realisation_request.letter_drafted" in await _events(ws, req["id"])


async def test_drafting_again_keeps_the_number_and_adds_a_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await _letter(client, ws, await _extension(client, ws))
    gen1 = await _generated(client, ws, first)
    # Nothing changed: the same letter, nothing new stored.
    again = await _letter(client, ws, first)
    assert again["letter_document_id"] == first["letter_document_id"]
    assert again["version"] == first["version"]
    assert (await _events(ws, first["id"])).count("realisation_request.letter_drafted") == 1
    audits = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id ORDER BY created_at",
        id=first["id"],
    )
    assert sum("letter_document_id" in (a[0] or {}) for a in audits) == 1
    # A changed reason makes a new draft version of the same letter and number.
    patched = await _patch(client, ws, again, {"reason": "The buyer's bank asked for more time"})
    second = await _letter(client, ws, patched)
    assert second["letter_document_id"] != first["letter_document_id"]
    changed = await rows(
        ws,
        "SELECT changes->'letter_document_id'->>'from' FROM audit_log "
        "WHERE subject_id = :id AND changes ? 'letter_document_id' ORDER BY created_at DESC",
        id=first["id"],
    )
    assert changed[0][0] == first["letter_document_id"]  # from = the previous letter
    gen2 = await _generated(client, ws, second)
    assert gen2["doc_number"] == gen1["doc_number"]
    assert gen2["lineage_id"] == gen1["lineage_id"]
    assert gen2["document_version"] == gen1["document_version"] + 1
    assert "The buyer's bank asked for more time" in await _html(client, ws, gen2)


# ---------------------------------------------------------------- AC5: write-off wording


async def test_a_write_off_letter_states_the_amount_and_currency_of_the_request(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    req = await _create(
        client,
        ws,
        {"kind": "write_off", "invoice_ids": [a["invoice"]["id"]], "amount": "123.4500"},
    )
    assert req["amount"] == "123.4500"
    drafted = await _letter(client, ws, req)
    out = await _html(client, ws, await _generated(client, ws, drafted))
    assert "Request for write-off of unrealised export proceeds" in out
    assert "We request that USD 123.45 be written off." in out
    assert "extended to" not in out


# ---------------------------------------------------------------- AC2 and AC4: sending


async def test_a_send_needs_a_letter_that_is_drafted_then_final(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank = await _bank(client, ws)
    req = await _extension(client, ws)
    missing = await _send(client, ws, req, bank, code=409)
    assert missing["details"]["code"] == "letter_missing"
    drafted = await _letter(client, ws, req)
    not_final = await _send(client, ws, drafted, bank, code=409)
    assert not_final["details"]["code"] == "letter_not_final"
    assert (
        await scalar(ws, "SELECT count(*) FROM approvals WHERE action_type = 'send_document'") == 0
    )


async def test_the_bank_must_be_a_bank(client: httpx.AsyncClient, ws: Workspace) -> None:
    req = await _sendable(client, ws)
    not_bank = await _bank(client, ws, roles=["customer"])
    refused = await _send(client, ws, req, not_bank, code=422)
    assert refused["details"]["code"] == "bank_party_role"
    unknown = {"party": str(uuid.uuid4()), "contact": str(uuid.uuid4())}
    assert (await _send(client, ws, req, unknown, code=422))["details"]["code"] == (
        "bank_party_not_found"
    )


async def test_only_a_draft_request_has_a_letter_drafted_or_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    withdrawn = await _patch(client, ws, req, {"status": "withdrawn"})
    refused = await _send(client, ws, withdrawn, bank, code=409)
    assert refused["details"]["code"] == "request_not_draft"
    again = ok(await client.post(f"{URL}/{req['id']}/letter", headers=ws.headers()), 409)
    assert again["details"]["code"] == "request_not_draft"


async def test_send_needs_the_current_version(client: httpx.AsyncClient, ws: Workspace) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    r = await client.post(
        f"{URL}/{req['id']}/send",
        json={"bank_party_id": bank["party"], "contact_ids": [bank["contact"]]},
        headers=ws.headers(),
    )
    assert r.status_code == 428
    await _send(client, ws, req, bank, code=412, version=req["version"] - 1)
    assert (
        await scalar(ws, "SELECT count(*) FROM approvals WHERE action_type = 'send_document'") == 0
    )


async def test_send_creates_one_pending_approval_and_nothing_in_the_outbox(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    before = await _outbox(ws)
    sent = await _send(client, ws, req, bank, message="Kindly find our request enclosed.")
    assert sent["status"] == "draft"
    assert sent["approval_id"] is not None
    approval = await get(client, f"{APPROVALS}/{sent['approval_id']}", ws.headers())
    assert approval["status"] == "pending"
    assert approval["action_type"] == "send_document"
    assert approval["subject_type"] == "realisation_request"
    assert approval["subject_id"] == req["id"]
    assert approval["channel"] == "email"
    assert approval["recipient"]["party_id"] == bank["party"]
    assert [c["id"] for c in approval["recipient"]["contacts"]] == [bank["contact"]]
    assert approval["payload"]["attachments"] == [req["letter_document_id"]]
    assert "Kindly find our request enclosed." in approval["payload"]["body"]
    assert await _outbox(ws) == before
    assert "realisation_request.sent" not in await _events(ws, req["id"])
    # Asking again while the approval is pending asks nobody twice.
    repeat = await _send(client, ws, sent, bank)
    assert repeat["approval_id"] == sent["approval_id"]
    count = await scalar(ws, "SELECT count(*) FROM approvals WHERE action_type = 'send_document'")
    assert count == 1


async def test_a_second_send_after_approval_but_before_delivery_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    sent = await _send(client, ws, req, bank)
    ok(
        await client.post(
            f"{APPROVALS}/{sent['approval_id']}/approve", json={}, headers=ws.headers()
        )
    )
    current = await get(client, f"{URL}/{req['id']}", ws.headers())
    assert current["status"] == "draft"  # approved, not yet delivered
    refused = await _send(client, ws, current, bank, code=409)
    assert refused["details"]["code"] == "send_in_progress"
    count = await scalar(ws, "SELECT count(*) FROM approvals WHERE action_type = 'send_document'")
    assert count == 1
    sender = FakeMessagingSender()
    assert (await _dispatcher(ws, sender).dispatch_tenant(ws.tenant_id)).sent == 1
    assert len(sender.delivered) == 1


# ---------------------------------------------------------------- AC3: delivery


async def test_the_request_becomes_sent_when_the_outbox_delivers_the_approved_letter(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    sent = await _send(client, ws, req, bank)
    sender = FakeMessagingSender()
    dispatcher = _dispatcher(ws, sender)
    assert (await dispatcher.dispatch_tenant(ws.tenant_id)).sent == 0  # nothing before approval
    approved = ok(
        await client.post(
            f"{APPROVALS}/{sent['approval_id']}/approve", json={}, headers=ws.headers()
        )
    )
    assert approved["status"] == "approved"
    assert (await get(client, f"{URL}/{req['id']}", ws.headers()))["status"] == "draft"
    report = await dispatcher.dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    [message] = sender.delivered.values()
    assert list(message.attachments) == [uuid.UUID(req["letter_document_id"])]
    after = await get(client, f"{URL}/{req['id']}", ws.headers())
    assert after["status"] == "sent"
    assert after["status_label"] == "Sent to bank"
    assert after["approval_id"] == sent["approval_id"]
    assert after["version"] == sent["version"] + 1
    assert (await _events(ws, req["id"])).count("realisation_request.sent") == 1
    # A later delivery attempt has nothing left to do.
    assert (await dispatcher.dispatch_tenant(ws.tenant_id)).sent == 0
    assert (await _events(ws, req["id"])).count("realisation_request.sent") == 1


async def test_a_rejected_approval_leaves_the_request_a_draft(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, ws)
    sent = await _send(client, ws, req, bank)
    rejected = ok(
        await client.post(
            f"{APPROVALS}/{sent['approval_id']}/reject",
            json={"reason": "Wrong bank (synthetic)"},
            headers=ws.headers(),
        )
    )
    assert rejected["status"] == "rejected"
    sender = FakeMessagingSender()
    assert (await _dispatcher(ws, sender).dispatch_tenant(ws.tenant_id)).sent == 0
    assert sender.delivered == {}
    after = await get(client, f"{URL}/{req['id']}", ws.headers())
    assert after["status"] == "draft"
    assert "realisation_request.sent" not in await _events(ws, req["id"])
    # The request can be sent again, with a new approval.
    again = await _send(client, ws, after, bank)
    assert again["approval_id"] not in (None, sent["approval_id"])


# ---------------------------------------------------------------- AC6: isolation and permissions


async def test_another_workspace_cannot_draft_or_send(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    req = await _sendable(client, ws)
    bank = await _bank(client, other_ws)
    assert (
        await client.post(f"{URL}/{req['id']}/letter", headers=other_ws.headers())
    ).status_code == 404
    r = await client.post(
        f"{URL}/{req['id']}/send",
        json={"bank_party_id": bank["party"], "contact_ids": [bank["contact"]]},
        headers=if_match(other_ws.headers(), req["version"]),
    )
    assert r.status_code == 404
    page = await get(client, f"{GENERATED}?type=REALISATION_REQUEST", other_ws.headers())
    assert page["items"] == []


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_without_finance_write_neither_action_is_allowed(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    req = await _sendable(client, ws)
    headers = await ws.add_member(role)
    assert (await client.post(f"{URL}/{req['id']}/letter", headers=headers)).status_code == 403
    r = await client.post(
        f"{URL}/{req['id']}/send",
        json={"bank_party_id": str(uuid.uuid4()), "contact_ids": [str(uuid.uuid4())]},
        headers=if_match(headers, req["version"]),
    )
    assert r.status_code == 403


# ---------------------------------------------------------------- the generic compose route


async def test_the_generic_compose_route_does_not_draft_the_letter(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    req = await _extension(client, ws)
    body = {"type": "REALISATION_REQUEST", "realisation_request_id": req["id"]}
    for url in (f"{API}/documents/generate", f"{API}/documents/generate/preview"):
        r = await client.post(url, json=body, headers=ws.headers())
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == "use_letter_endpoint"
    for role in (Role.OPS, Role.SALES):
        headers = await ws.add_member(role)
        r = await client.post(f"{API}/documents/generate", json=body, headers=headers)
        assert r.status_code in (403, 422), r.text
    assert (await get(client, f"{URL}/{req['id']}", ws.headers()))["letter_document_id"] is None
    page = await get(client, f"{GENERATED}?type=REALISATION_REQUEST", ws.headers())
    assert page["items"] == []
