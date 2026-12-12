# ruff: noqa: F811
"""Draft with AI per-kind permission (#879, ADR 0456 "Draft with AI"): a kind needs the permission
of the route that saves its form. Finance drafts credit notes and LC applications; Sales,
Operations and Purchasing no longer draft registration, company profile or LC application; a
denied kind reads nothing, calls no model and writes no draft, meter record or event. Real
database, fake model."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.ai.drafts.kinds import KINDS, DraftKind
from app.clients.llm.fake import FakeLLMProvider
from app.core.ai_usage import Meter
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.ai_usage import AIUsageEvent
from app.models.audit import DomainEvent
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.support import receivable
from tests.integration.platform_access.support import MEMBERS, member_id
from tests.integration.sales.support import ok, problem
from tests.integration.test_ai_drafts_amounts_api import EMAIL, TASK, note_body, note_output
from tests.integration.test_ai_drafts_api import (  # noqa: F401 - fixtures
    URL,
    app,
    deployment,
    drafts_of,
    fake_llm,
    fld,
    output,
    storage,
    sys_ctx,
)

PARTY_TEXT = "Acme GmbH, Berlin"
REG_TEXT = "Importer-Exporter Code certificate. IEC : 0512345678. Country IN."
LC_TEXT = "Port of loading: Nhava Sheva, India. Partial shipments: allowed."


def body(kind: str, text: str = PARTY_TEXT) -> dict[str, Any]:
    return {"kind": kind, "source": {"text": text}}


def party_output() -> dict[str, object]:
    return output(fld("legal_name", "Acme GmbH", "Acme GmbH", "text"))


def registration_output() -> dict[str, object]:
    return output(
        fld("type_code", "IEC", "Importer-Exporter Code", "text"),
        fld("number", "0512345678", "IEC : 0512345678", "text"),
    )


def lc_output() -> dict[str, object]:
    return output(
        fld("port_of_loading", "Nhava Sheva, India", "Port of loading: Nhava Sheva, India", "text"),
        fld("partial_shipments_text", "allowed", "Partial shipments: allowed", "text"),
    )


async def nothing_written(ws: Workspace, fake: FakeLLMProvider) -> None:
    assert fake.calls == []
    assert await drafts_of(ws) == []
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        meter = select(AIUsageEvent).where(AIUsageEvent.meter == Meter.AI_DRAFTS.value)
        assert list((await s.execute(meter)).scalars()) == []
        offered = select(DomainEvent).where(DomainEvent.type == "ai_draft.offered")
        assert list((await s.execute(offered)).scalars()) == []


def forbidden(r: httpx.Response, kind: str, permission: str) -> None:
    got = problem(r, 403, "draft_kind_forbidden")
    assert got["detail"] == "Your role can't fill this form."  # title: the class's own
    assert "context" not in got  # logged with the kind and permission, never rendered
    assert KINDS[DraftKind(kind)].permission.value == permission  # the table's


# ---------------------------------------------------------------- AC1


async def test_ac1_finance_drafts_a_credit_note(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)  # a USD invoice
    finance = await ws.add_member(Role.FINANCE)
    text = "We agree a credit note of USD 1,250.00 for 12 damaged drums."
    fake_llm.push(TASK, note_output())
    got = await ok(await client.post(URL, json=note_body(rec.invoice["id"], text), headers=finance))
    amount = next(f for f in got["fields"] if f["path"] == "amount")
    assert Decimal(amount["value"]) == Decimal("1250.00")
    assert amount["from_source"] is True
    assert len(fake_llm.calls) == 1
    assert len(await drafts_of(ws)) == 1
    outcome = {"status": "discarded", "kept": [], "changed": []}
    r = await client.post(f"{URL}/{got['draft_id']}/outcome", json=outcome, headers=finance)
    assert r.status_code == 204, r.text
    # Finance may also draft an LC application (`POST /letters-of-credit` as applicant).
    fake_llm.push(TASK, lc_output())
    r = await client.post(URL, json=body("lc_application", LC_TEXT), headers=finance)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    ("role", "kind", "permission"),
    [
        (Role.FINANCE, "party", "master:write"),
        (Role.FINANCE, "quotation", "trade:write"),
        (Role.SALES, "credit_note", "finance:write"),
        (Role.SALES, "registration", "settings:manage"),
        (Role.SALES, "company_profile", "settings:manage"),
        (Role.SALES, "lc_application", "finance:write"),
        (Role.OPERATIONS, "registration", "settings:manage"),
        (Role.OPERATIONS, "company_profile", "settings:manage"),
        (Role.OPERATIONS, "lc_application", "finance:write"),
        (Role.PURCHASING, "registration", "settings:manage"),
        (Role.PURCHASING, "company_profile", "settings:manage"),
        (Role.PURCHASING, "lc_application", "finance:write"),
        (Role.ADMIN, "credit_note", "finance:write"),
        (Role.ADMIN, "lc_application", "finance:write"),
    ],
)
async def test_ac2_kind_denied_before_reading(
    request: pytest.FixtureRequest,
    client: httpx.AsyncClient,
    ws: Workspace,
    fake_llm: FakeLLMProvider,
    role: Role,
    kind: str,
    permission: str,
) -> None:
    rec = await receivable(client, ws)
    member = await ws.add_member(role)
    req = note_body(rec.invoice["id"]) if kind == "credit_note" else body(kind)
    # One request id, so the problem bodies compare byte for byte (`traceId`).
    fixed = {**member, "x-request-id": "ac2-kind-denied"}
    own = await client.post(URL, json=req, headers=fixed)
    forbidden(own, kind, permission)
    if kind == "credit_note":  # without a subject too
        no_subject = {"kind": "credit_note", "source": {"text": EMAIL}}
        forbidden(await client.post(URL, json=no_subject, headers=member), kind, permission)
    if role is Role.SALES and kind == "credit_note":
        # Another tenant's invoice and an id that exists nowhere: the same 403, byte for byte
        # (no 404 first, nothing that tells the ids apart, no context).
        make_workspace: WorkspaceFactory = request.getfixturevalue("make_workspace")
        other = await make_workspace()
        theirs = await receivable(client, other)
        for invoice_id in (theirs.invoice["id"], uuid.uuid4()):
            r = await client.post(URL, json=note_body(invoice_id), headers=fixed)
            assert r.status_code == 403, r.text
            assert r.content == own.content
        await nothing_written(other, fake_llm)
    await nothing_written(ws, fake_llm)


async def test_ac2_admin_drafts_a_registration(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    fake_llm.push(TASK, registration_output())
    r = await client.post(URL, json=body("registration", REG_TEXT), headers=admin)
    assert r.status_code != 403, r.text
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("role", [Role.SALES, Role.OPERATIONS, Role.PURCHASING])
async def test_ac2_trade_roles_keep_their_kinds(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, role: Role
) -> None:
    member = await ws.add_member(role)
    fake_llm.push(TASK, party_output())
    r = await client.post(URL, json=body("party"), headers=member)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- AC3


async def _kinds(client: httpx.AsyncClient, headers: dict[str, str]) -> list[str]:
    r = await client.get(f"{URL}/kinds", headers=headers)
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return [str(k["kind"]) for k in rows]


async def test_ac3_kinds_listed_per_caller(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = set(await _kinds(client, await ws.add_member(Role.FINANCE)))
    assert {"credit_note", "lc_application"} <= finance
    assert not {"party", "quotation", "price_list", "registration", "company_profile"} & finance
    for role in (Role.SALES, Role.OPERATIONS, Role.PURCHASING):
        got = set(await _kinds(client, await ws.add_member(role)))
        assert {"quotation", "party", "price_list"} <= got, role
        assert not {"credit_note", "registration", "company_profile", "lc_application"} & got
    admin = set(await _kinds(client, await ws.add_member(Role.ADMIN)))
    assert {"registration", "company_profile", "party"} <= admin
    assert not {"credit_note", "lc_application"} & admin
    assert await _kinds(client, ws.headers()) == [k.value for k in KINDS]


# ---------------------------------------------------------------- AC4


async def test_ac4_gates_and_outcome(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(URL, json=body("party"), headers=viewer)
    assert r.status_code == 403, r.text
    assert (r.json().get("details") or {}).get("code") != "draft_kind_forbidden"
    assert (await client.get(f"{URL}/kinds", headers=viewer)).status_code == 403
    # Drafted as Sales, then the member becomes Finance: the party draft's outcome is refused.
    member = await ws.add_member(Role.SALES)
    fake_llm.push(TASK, party_output())
    draft_id = (await ok(await client.post(URL, json=body("party"), headers=member)))["draft_id"]
    mid = await member_id(client, ws, member)
    r = await client.patch(f"{MEMBERS}/{mid}", json={"role": "finance"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    outcome = {"status": "discarded", "kept": [], "changed": []}
    forbidden(
        await client.post(f"{URL}/{draft_id}/outcome", json=outcome, headers=member),
        "party",
        "master:write",
    )
    rows = await drafts_of(ws)
    assert [row.status for row in rows] == ["offered"]
    # Someone else's draft is still 404 first.
    finance = await ws.add_member(Role.FINANCE)
    problem(
        await client.post(f"{URL}/{draft_id}/outcome", json=outcome, headers=finance),
        404,
        "ai_draft_not_found",
    )


# ---------------------------------------------------------------- AC5


async def test_ac5_other_tenant_invoice_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    make_workspace: WorkspaceFactory,
    fake_llm: FakeLLMProvider,
) -> None:
    other = await make_workspace()
    theirs = await receivable(client, other)
    finance = await ws.add_member(Role.FINANCE)
    r = await client.post(URL, json=note_body(theirs.invoice["id"]), headers=finance)
    assert r.status_code == 404, r.text
    await nothing_written(ws, fake_llm)
    assert await drafts_of(other) == []
