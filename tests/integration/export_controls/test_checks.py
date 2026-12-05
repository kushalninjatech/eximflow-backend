"""Export-control checks end to end (#116, ADR 0284): confirming a sales order and filing its
export declaration wait for every line's decision; the export-control tab (SO-02i) and its
decisions API with permissions, If-Match, audit and events, tenant isolation; clearing the
declaration draws the licence down once, cancelling gives it back; CI and PI print the DCS legend
and each controlled line's code.

No real pack declares a regime yet (AC8): these tests put a synthetic EAR regime, whose legend
treatment is the US pack's Destination Control Statement, into a copy of the IN pack (the
workspace's home pack). All data is synthetic."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.export_controls import ExportControlDecision
from app.models.task import Task
from app.packs.base import CountryPack
from app.packs.registry import get_pack, list_packs
from app.repositories.event_hooks import HookScope
from app.services.export_controls import drawdowns
from tests.integration.compose.support import GENERATED, generate, world
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import sb_body, sb_date
from tests.integration.export_controls.test_classifications_api import with_fake_uploads
from tests.integration.orders_support import party
from tests.integration.platform_access.support import create_role, member_with_role
from tests.services.export_controls.regimes import ear

pytestmark = pytest.mark.asyncio

API = "/api/v1"
SO = f"{API}/orders/sales-orders"
LICENCES = f"{API}/export-licences"
DECLARATIONS = f"{API}/customs-declarations"
DCS_CODE = "DESTINATION_CONTROL_STATEMENT"
NO = {"military_end_use": False, "wmd_concern": False, "sanctioned_end_user": False}

_DCS = get_pack("US").tax_treatment(DCS_CODE)
assert _DCS is not None
assert _DCS.legend is not None
DCS = _DCS
DCS_LEGEND: str = _DCS.legend
EAR = ear(legend_treatment=DCS_CODE)


def lookup(code: str | None) -> CountryPack:
    """The real pack; the IN pack also declares the synthetic EAR regime and carries the DCS."""
    pack = get_pack(code)
    if pack.code != "IN":
        return pack
    return dataclasses.replace(
        pack, export_control_regimes=(EAR,), tax_treatments=(*pack.tax_treatments, DCS)
    )


@pytest.fixture
def regimes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.export_controls.get_pack", lookup)
    monkeypatch.setattr(
        "app.services.export_controls.list_packs",
        lambda: tuple(lookup(p.code) for p in list_packs()),
    )
    monkeypatch.setattr("app.services.export_controls.evaluation.get_pack", lookup)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    return with_fake_uploads(app)


# ---------------------------------------------------------------- helpers


def ok(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return r.json()


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    return details.get("code") if isinstance(details, dict) else None


def problems(r: httpx.Response) -> list[dict[str, Any]]:
    assert r.status_code == 409, r.text
    assert code(r) == "export_control_unresolved", r.text
    found: list[dict[str, Any]] = r.json()["details"]["problems"]
    return found


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def sql(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


async def buyer(client: httpx.AsyncClient, ws: Workspace, country: str = "AE") -> str:
    return await party(
        client, ws, f"Synthetic Gulf Telecom {uuid.uuid4().hex[:6]}", ["customer"], country=country
    )


async def product(client: httpx.AsyncClient, ws: Workspace) -> str:
    body = {
        "sku": f"ENC-{uuid.uuid4().hex[:6]}",
        "name": "Synthetic encryption module",
        "category": "other",
        "unit": "C62",
    }
    return str(ok(await client.post(f"{API}/products", json=body, headers=ws.headers()), 201)["id"])


async def classify(
    client: httpx.AsyncClient, ws: Workspace, product_id: str, code: str | None = "5A002"
) -> dict[str, Any]:
    body = {
        "regime": "EAR",
        "code": code,
        "not_listed": code is None,
        "method": "advisor",
    }
    r = await client.post(
        f"{API}/products/{product_id}/export-controls", json=body, headers=ws.headers()
    )
    data: dict[str, Any] = ok(r, 201)
    return data


async def order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer: str,
    *products: str,
    qty: str = "20",
    price: str = "1000.0000",
) -> dict[str, Any]:
    body = {
        "customer_id": customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [
            {
                "product_id": p,
                "description": "Synthetic encryption module",
                "quantity": qty,
                "unit": "C62",
                "unit_price": price,
            }
            for p in products
        ],
    }
    data: dict[str, Any] = ok(await client.post(SO, json=body, headers=ws.headers()), 201)
    return data


async def confirm(
    client: httpx.AsyncClient,
    ws: Workspace,
    so: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=headers or ws.headers()
    )


def decision_url(so: dict[str, Any], line_no: int = 1, regime: str = "EAR") -> str:
    line = next(ln for ln in so["lines"] if ln["line_no"] == line_no)
    return f"{SO}/{so['id']}/lines/{line['id']}/export-control/{regime}"


async def decide(
    client: httpx.AsyncClient,
    ws: Workspace,
    so: dict[str, Any],
    body: dict[str, Any],
    *,
    line_no: int = 1,
    headers: dict[str, str] | None = None,
    version: int | None = None,
) -> httpx.Response:
    h = dict(headers or ws.headers())
    if version is not None:
        h["If-Match"] = f'W/"{version}"'
    return await client.put(decision_url(so, line_no), json=body, headers=h)


async def status(client: httpx.AsyncClient, ws: Workspace, so: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = ok(
        await client.get(f"{SO}/{so['id']}/export-control", headers=ws.headers())
    )
    return data


async def licence(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer: str,
    *,
    used: str = "120000",
    **kw: Any,
) -> dict[str, Any]:
    """A global licence covering AE and the buyer for 5A002, cap USD 500,000 (used 120,000)."""
    today = clock.now().date()
    body = {
        "regime": "EAR",
        "authority": "BIS",
        "number": f"D{uuid.uuid4().hex[:7].upper()}",
        "kind": "global",
        "valid_from": (today - timedelta(days=200)).isoformat(),
        "valid_to": (today + timedelta(days=500)).isoformat(),
        "currency": "USD",
        "value_cap": "500000",
        "countries": ["AE"],
        "end_users": [{"name": "Synthetic Gulf Telecom", "country": "AE", "party_id": customer}],
        "items": [{"code": "5A002"}],
        **kw,
    }
    data: dict[str, Any] = ok(await client.post(LICENCES, json=body, headers=ws.headers()), 201)
    if used != "0":
        await sql(
            ws, "UPDATE export_licences SET value_used = :v WHERE id = :id", v=used, id=data["id"]
        )
    return data


async def read_licence(client: httpx.AsyncClient, ws: Workspace, licence_id: str) -> dict[str, Any]:
    data: dict[str, Any] = ok(await client.get(f"{LICENCES}/{licence_id}", headers=ws.headers()))
    return data


NLR = {"licence_required": False, "reason": "NLR: AT only, not to an embargoed country"}


# ---------------------------------------------------------------- AC1


async def test_ac1_confirming_waits_for_a_decision_then_passes(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    [problem] = problems(await confirm(client, ws, so))
    assert problem == {
        "line_id": so["lines"][0]["id"],
        "line_no": 1,
        "product_id": pid,
        "regime": "EAR",
        "status": "needs_decision",
    }
    r = await decide(client, ws, so, NLR)
    d = ok(r)
    assert r.headers["ETag"] == 'W/"1"'
    assert (d["licence_required"], d["reason"], d["code"]) == (False, NLR["reason"], "5A002")
    tab = await status(client, ws, so)
    assert tab["ok"] is True
    assert tab["regimes"] == ["EAR"]
    assert tab["destination_country"] == "AE"
    assert [(ln["status"], ln["decision"]["id"]) for ln in tab["lines"]] == [("ok", d["id"])]
    confirmed = ok(await confirm(client, ws, so))
    assert confirmed["status"] == "confirmed"


async def test_ac1_the_example_global_licence_covers_the_order(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """SO line 1, "Synthetic encryption module" EAR 5A002 to an AE buyer, USD 20,000 against a
    global licence covering AE, cap USD 500,000 with 120,000 used."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    ("overrides", "used"),
    [
        ({"countries": ["DE"]}, "120000"),  # doesn't cover the destination
        ({"items": [{"code": "5A992"}]}, "120000"),  # nor the item
        ({}, "490000"),  # 10,000 left for a 20,000 line
    ],
)
async def test_ac2_a_licence_that_doesnt_cover_or_lacks_balance_is_insufficient(
    client: httpx.AsyncClient,
    ws: Workspace,
    regimes: None,
    overrides: dict[str, Any],
    used: str,
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer, used=used, **overrides)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    assert [p["status"] for p in problems(await confirm(client, ws, so))] == [
        "licence_insufficient"
    ]
    assert [ln["status"] for ln in (await status(client, ws, so))["lines"]] == [
        "licence_insufficient"
    ]
    # A covering licence with balance: confirmation passes.
    good = await licence(client, ws, customer)
    ok(
        await decide(
            client, ws, so, {"licence_required": True, "licence_id": good["id"]}, version=1
        )
    )
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"


# ---------------------------------------------------------------- AC3


async def test_ac3_an_unclassified_product_needs_classification(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    so = await order(client, ws, customer, pid)
    [problem] = problems(await confirm(client, ws, so))
    assert problem["status"] == "needs_classification"
    [line] = (await status(client, ws, so))["lines"]
    assert (line["status"], line["code"], line["not_listed"], line["decision"]) == (
        "needs_classification",
        None,
        None,
        None,
    )
    # No decision before the product is classified.
    r = await decide(client, ws, so, NLR)
    assert (r.status_code, code(r)) == (409, "product_not_classified")


# ---------------------------------------------------------------- AC4


async def test_ac4_catch_all_for_a_product_not_on_the_list(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid, code=None)  # EAR99
    so = await order(client, ws, customer, pid)
    assert [p["status"] for p in problems(await confirm(client, ws, so))] == ["needs_decision"]
    missing = await decide(client, ws, so, {"licence_required": False})
    assert (missing.status_code, code(missing)) == (422, "export_control_catch_all_required")

    flagged = {"licence_required": False, "catch_all": {**NO, "wmd_concern": True}}
    d = ok(await decide(client, ws, so, flagged))
    assert d["overridden_by"] is None
    assert [p["status"] for p in problems(await confirm(client, ws, so))] == ["catch_all_flagged"]

    # Overrides need the reason and someone who decides approvals; a "no" needs no override.
    no_reason = await decide(client, ws, so, {**flagged, "override": True}, version=1)
    assert (no_reason.status_code, code(no_reason)) == (422, "export_control_reason_required")
    clean = {"licence_required": False, "catch_all": NO, "override": True, "reason": "x"}
    unneeded = await decide(client, ws, so, clean, version=1)
    assert (unneeded.status_code, code(unneeded)) == (422, "export_control_override_unneeded")
    viewer = await ws.add_member(Role.VIEWER)
    denied = await decide(
        client, ws, so, {**flagged, "override": True, "reason": "x"}, headers=viewer, version=1
    )
    assert denied.status_code == 403

    reason = "End user verified by the compliance officer; civil telecom network"
    finance = await ws.add_member(Role.FINANCE)  # approvals:decide without trade:write
    plain = await decide(client, ws, so, flagged, headers=finance, version=1)
    assert (plain.status_code, code(plain)) == (403, "export_control_decision_forbidden")
    overridden = ok(
        await decide(
            client,
            ws,
            so,
            {**flagged, "override": True, "reason": reason},
            headers=finance,
            version=1,
        )
    )
    assert overridden["overridden_by"] is not None
    assert overridden["version"] == 2
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"
    trail = await audits(ws, so["id"])
    assert any(reason in (a.summary or "") for a in trail)


async def test_ac4_override_needs_approvals_decide(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """A member whose custom role writes trade data but doesn't decide approvals records the
    catch-all answers, and can't let a "yes" through (403 over the route)."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid, code=None)
    so = await order(client, ws, customer, pid)
    trader_role = await create_role(
        client,
        ws,
        {
            "name": "Trade desk without approvals",
            "permissions": ["tenant:read", "master:read", "trade:read", "trade:write"],
        },
    )
    assert "approvals:decide" not in trader_role["permissions"]
    trader = await member_with_role(client, ws, trader_role)
    flagged = {"licence_required": False, "catch_all": {**NO, "military_end_use": True}}
    ok(await decide(client, ws, so, flagged, headers=trader))
    denied = await decide(
        client, ws, so, {**flagged, "override": True, "reason": "x"}, headers=trader, version=1
    )
    assert (denied.status_code, code(denied)) == (403, "export_control_override_forbidden")
    assert [p["status"] for p in problems(await confirm(client, ws, so))] == ["catch_all_flagged"]


# ---------------------------------------------------------------- AC5 filing


async def shipped(
    client: httpx.AsyncClient, ws: Workspace, so: dict[str, Any], customer: str
) -> dict[str, Any]:
    """A shipment to AE carrying the order's line 1 (20 pieces, USD 20,000)."""
    shipment = ok(
        await client.post(
            f"{API}/shipments",
            json={
                "customer_id": customer,
                "destination_country": "AE",
                "origin_country": "IN",
                "pol": "INNSA",
                "pod": "AEJEA",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "advance",
                "sales_order_id": so["id"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    line = so["lines"][0]
    ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/lines",
            json={
                "product_id": line["product_id"],
                "sales_order_line_id": line["id"],
                "description": "Synthetic encryption module",
                "hs_code": "8543.70",
                "quantity": "20",
                "quantity_unit": "C62",
                "value_amount": "20000.00",
                "value_currency": "USD",
            },
            headers=ws.headers(),
        ),
        201,
    )
    data: dict[str, Any] = shipment
    return data


async def test_ac5_filing_the_export_declaration_reruns_the_evaluation(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    shipment = await shipped(client, ws, so, customer)
    refused = await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers())
    [problem] = problems(refused)
    assert problem["status"] == "needs_decision"
    assert problem["regime"] == "EAR"
    # A draft isn't filed: it can be recorded; filing it later (draft → filed) is checked.
    draft = ok(
        await client.post(
            DECLARATIONS,
            json=sb_body(shipment["id"], number=None, declaration_date=None),
            headers=ws.headers(),
        ),
        201,
    )
    assert draft["status"] == "draft"
    number = {
        "number": f"{uuid.uuid4().int % 10_000_000:07d}",
        "declaration_date": sb_date().isoformat(),
    }
    h = {**ws.headers(), "If-Match": f'W/"{draft["version"]}"'}
    problems(await client.patch(f"{DECLARATIONS}/{draft['id']}", json=number, headers=h))

    ok(await decide(client, ws, so, NLR))
    filed = ok(await client.patch(f"{DECLARATIONS}/{draft['id']}", json=number, headers=h))
    assert filed["status"] == "filed"
    # A filed declaration's later edits are not re-checked; nor is a new one once decided.
    ok(await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201)


# ---------------------------------------------------------------- AC6 drawdown


async def test_ac6_clearing_draws_the_licence_once(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    shipment = await shipped(client, ws, so, customer)
    decl = ok(
        await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201
    )
    url = f"{DECLARATIONS}/{decl['id']}/events"
    day = (sb_date() + timedelta(days=1)).isoformat()
    ok(await client.post(url, json={"kind": "leo", "date": day}, headers=ws.headers()), 201)
    after = await read_licence(client, ws, lic["id"])
    assert after["value_used"] == "140000.0000"
    assert after["value_balance"] == "360000.0000"
    [drawdown] = after["drawdowns"]
    assert (drawdown["value"], drawdown["currency"]) == ("20000.0000", "USD")
    assert drawdown["shipment_id"] == shipment["id"]
    assert drawdown["reversed_at"] is None

    # The goods leave (a second drawing event) and the clearance event is replayed: no double.
    egm = {"kind": "egm", "date": day, "ref": "EGM-5521"}
    ok(await client.post(url, json=egm, headers=ws.headers()), 201)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        recorded = list(
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(decl["id"]),
                        DomainEvent.type == "customs_declaration.event_recorded",
                    )
                )
            ).scalars()
        )
        assert len(recorded) == 2
        for e in recorded:
            assert await drawdowns.build(HookScope(s), sys_ctx(ws)).on_event(e) == 0
    after = await read_licence(client, ws, lic["id"])
    assert after["value_used"] == "140000.0000"
    assert len(after["drawdowns"]) == 1
    licence_events = await events(ws, lic["id"])
    assert [e.type for e in licence_events if e.type == "export_licence.drawn"] == [
        "export_licence.drawn"
    ]
    assert any("drawn down" in (a.summary or "") for a in await audits(ws, lic["id"]))

    # Cancelling another, uncleared export declaration of the shipment gives nothing back.
    other = ok(
        await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201
    )
    cancel = {"to": "cancelled", "reason": "Filed twice"}
    ok(
        await client.post(
            f"{DECLARATIONS}/{other['id']}/transitions",
            json=cancel,
            headers={**ws.headers(), "If-Match": 'W/"1"'},
        )
    )
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "140000.0000"

    # AC6 "cancelling reverses" can't happen through the app: customs refuses cancelling a
    # cleared declaration (ADR 0098), so the licence stays drawn. Raised in the PR.
    current = ok(await client.get(f"{DECLARATIONS}/{decl['id']}", headers=ws.headers()))
    refused = await client.post(
        f"{DECLARATIONS}/{decl['id']}/transitions",
        json={"to": "cancelled", "reason": "Wrong exporter"},
        headers={**ws.headers(), "If-Match": f'W/"{current["version"]}"'},
    )
    assert (refused.status_code, code(refused)) == (409, "declaration_cleared")
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "140000.0000"


async def test_reversal_code_if_adr_0098_lets_a_cleared_declaration_be_cancelled(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """Not AC6 as met: the reversal hook is dormant while customs refuses cancelling a cleared
    declaration (ADR 0098, raised for the orchestrator). This pins what it does if that changes,
    by putting the cleared declaration back to `filed` in SQL first."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    shipment = await shipped(client, ws, so, customer)
    decl = ok(
        await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201
    )
    day = (sb_date() + timedelta(days=1)).isoformat()
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl['id']}/events",
            json={"kind": "leo", "date": day},
            headers=ws.headers(),
        ),
        201,
    )
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "140000.0000"
    current = ok(await client.get(f"{DECLARATIONS}/{decl['id']}", headers=ws.headers()))
    await sql(ws, "UPDATE customs_declarations SET status = 'filed' WHERE id = :id", id=decl["id"])
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl['id']}/transitions",
            json={"to": "cancelled", "reason": "Wrong exporter"},
            headers={**ws.headers(), "If-Match": f'W/"{current["version"]}"'},
        )
    )
    back = await read_licence(client, ws, lic["id"])
    assert back["value_used"] == "120000.0000"
    assert back["drawdowns"][0]["reversed_at"] is not None
    assert "export_licence.drawdown_reversed" in {e.type for e in await events(ws, lic["id"])}


async def test_ac6_quantity_is_drawn_in_the_licence_unit(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(
        client,
        ws,
        customer,
        used="0",
        currency=None,
        value_cap=None,
        quantity_cap="100",
        quantity_unit="C62",
    )
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    shipment = await shipped(client, ws, so, customer)
    decl = ok(
        await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201
    )
    day = (sb_date() + timedelta(days=1)).isoformat()
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl['id']}/events",
            json={"kind": "leo", "date": day},
            headers=ws.headers(),
        ),
        201,
    )
    after = await read_licence(client, ws, lic["id"])
    assert (after["quantity_used"], after["quantity_balance"]) == ("20.0000", "80.0000")
    assert after["drawdowns"][0]["value"] is None


async def clear_declaration(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> str:
    """File the shipment's export declaration and record customs' clearance (LEO)."""
    decl = ok(await client.post(DECLARATIONS, json=sb_body(shipment_id), headers=ws.headers()), 201)
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl['id']}/events",
            json={"kind": "leo", "date": (sb_date() + timedelta(days=1)).isoformat()},
            headers=ws.headers(),
        ),
        201,
    )
    return str(decl["id"])


async def drawdown_tasks(ws: Workspace, shipment_id: str) -> list[Task]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Task).where(
                Task.shipment_id == uuid.UUID(shipment_id),
                Task.subject_type == drawdowns.UNMEASURED_SUBJECT,
            )
        )
        return list(rows.scalars())


@pytest.mark.parametrize("partly", [False, True])
async def test_a_drawdown_that_can_t_be_measured_fails_visibly(
    client: httpx.AsyncClient, ws: Workspace, regimes: None, partly: bool
) -> None:
    """A EUR licence and a USD line: the rate on file when the declaration was filed is gone by
    clearance. Nothing (or only the quantity) can be drawn: the licence gets an event and the
    shipment a task for its owner to record the rest by hand, once even if the event replays."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    terms: dict[str, Any] = {"currency": "EUR", "value_cap": "500000"}
    if partly:
        terms |= {"quantity_cap": "100", "quantity_unit": "C62"}
    lic = await licence(client, ws, customer, used="0", **terms)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    shipment = await shipped(client, ws, so, customer)
    rate = ok(
        await client.post(
            f"{API}/fx-rates",
            json={
                "base": "USD",
                "quote": "EUR",
                "rate": "0.9000",
                "rate_date": clock.now().date().isoformat(),
            },
            headers=ws.headers(),
        ),
        201,
    )
    decl = ok(
        await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201
    )
    ok(
        await client.delete(
            f"{API}/fx-rates/{rate['id']}",
            headers={**ws.headers(), "If-Match": f'W/"{rate["version"]}"'},
        )
    )
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl['id']}/events",
            json={"kind": "leo", "date": (sb_date() + timedelta(days=1)).isoformat()},
            headers=ws.headers(),
        ),
        201,
    )

    after = await read_licence(client, ws, lic["id"])
    assert after["value_used"] == "0.0000"
    if partly:
        assert after["quantity_used"] == "20.0000"
        [row] = after["drawdowns"]
        assert (row["quantity"], row["value"]) == ("20.0000", None)
    else:
        assert after["drawdowns"] == []
    [flag] = [e for e in await events(ws, lic["id"]) if e.type.endswith("_unmeasured")]
    assert flag.payload["shipment_line_id"] is not None
    assert flag.payload["partly_drawn"] is partly
    assert "USD to EUR" in flag.payload["reasons"][0]
    [task] = await drawdown_tasks(ws, shipment["id"])
    assert (task.status, task.priority, task.record_type) == ("open", "high", "shipment")
    assert lic["number"] in task.title
    assert task.detail is not None
    assert ("part that could be measured was drawn" in task.detail) is partly

    # The clearance event replayed (and the goods leaving): still one flag, one task.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        recorded = list(
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(decl["id"]),
                        DomainEvent.type == "customs_declaration.event_recorded",
                    )
                )
            ).scalars()
        )
        for e in recorded:
            await drawdowns.build(HookScope(s), sys_ctx(ws)).on_event(e)
    assert len(await drawdown_tasks(ws, shipment["id"])) == 1
    flags = [e for e in await events(ws, lic["id"]) if e.type.endswith("_unmeasured")]
    assert len(flags) == 1
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "0.0000"


async def test_a_shipment_line_from_no_order_line_is_linked_then_decided(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """An ad-hoc shipment's line has no sales-order line to hold a decision: filing says
    `needs_order_line` (not a `needs_decision` nobody can settle); linking the line to the order
    line it delivers and deciding there lets the declaration be filed."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    shipment = ok(
        await client.post(
            f"{API}/shipments",
            json={
                "customer_id": customer,
                "destination_country": "AE",
                "origin_country": "IN",
                "pol": "INNSA",
                "pod": "AEJEA",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "advance",
            },
            headers=ws.headers(),
        ),
        201,
    )
    line = ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/lines",
            json={
                "product_id": pid,
                "description": "Synthetic encryption module",
                "hs_code": "8543.70",
                "quantity": "20",
                "quantity_unit": "C62",
                "value_amount": "20000.00",
                "value_currency": "USD",
            },
            headers=ws.headers(),
        ),
        201,
    )
    refused = await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers())
    [problem] = problems(refused)
    assert (problem["line_id"], problem["status"]) == (line["id"], "needs_order_line")
    assert "linked to the order line" in refused.json()["detail"]

    so = await order(client, ws, customer, pid)
    ok(await decide(client, ws, so, NLR))
    ok(
        await client.patch(
            f"{API}/shipments/{shipment['id']}/lines/{line['id']}",
            json={"sales_order_line_id": so["lines"][0]["id"]},
            headers=ws.headers(),
        )
    )
    ok(await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201)


async def test_a_shipped_line_s_drawdown_isn_t_counted_twice_on_the_tab(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """The licence has USD 30,000 left for the order's USD 20,000; once the shipment draws it,
    the order's tab must not count the shipped quantity again against the USD 10,000 left."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer, used="470000")
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"
    shipment = await shipped(client, ws, so, customer)
    await clear_declaration(client, ws, shipment["id"])
    assert (await read_licence(client, ws, lic["id"]))["value_balance"] == "10000.0000"
    tab = await status(client, ws, so)
    assert [ln["status"] for ln in tab["lines"]] == ["ok"]
    assert tab["ok"] is True


async def test_unresolved_export_controls_open_no_credit_hold(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """The guard runs before the credit check: a buyer over its credit limit with an undecided
    controlled line gets the export-control 409 and no credit hold; once decided, the credit
    check runs and holds the order (202)."""
    buyer_party = ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Synthetic Gulf Telecom {uuid.uuid4().hex[:6]}",
                "roles": ["customer"],
                "country": "AE",
                "credit_limit_amount": "10",
                "credit_limit_currency": "USD",
            },
            headers=ws.headers(),
        ),
        201,
    )
    ok(
        await client.post(
            f"{API}/fx-rates",
            json={
                "base": "USD",
                "quote": "INR",
                "rate": "80.0000",
                "rate_date": clock.now().date().isoformat(),
            },
            headers=ws.headers(),
        ),
        201,
    )
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, buyer_party["id"], pid)
    problems(await confirm(client, ws, so))
    unchanged = ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert unchanged["credit_hold"] is None
    assert unchanged["status"] != "confirmed"

    ok(await decide(client, ws, so, NLR))
    held = await confirm(client, ws, so)
    assert held.status_code == 202, held.text
    assert held.json()["credit_hold"]["status"] == "pending"


# ---------------------------------------------------------------- AC7 legend


async def test_ac7_pi_and_ci_print_the_legend_and_each_controlled_code(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    w = await world(client, ws)
    await classify(client, ws, w.product)
    if w.sales_order["status"] == "draft":
        ok(
            await client.post(
                f"{SO}/{w.sales_order['id']}/issue-proforma", json={}, headers=ws.headers()
            )
        )
    pi = await generate(client, ws, "PI", sales_order_id=w.sales_order["id"])
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    for gen in (pi, ci):
        r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
        html = r.text
        assert html.count(DCS_LEGEND) == 1
        assert '<p class="export-control-code">#1 EAR 5A002</p>' in html


async def test_ac7_no_legend_for_unlisted_or_unregulated_goods(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    w = await world(client, ws)
    await classify(client, ws, w.product, code=None)  # EAR99: no DCS
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    html = (await client.get(f"{GENERATED}/{ci['id']}/html", headers=ws.headers())).text
    assert DCS_LEGEND not in html
    assert "export-control" not in html


# ---------------------------------------------------------------- AC8 no regime


async def test_ac8_a_workspace_without_regimes_is_unaffected(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    so = await order(client, ws, customer, pid)
    tab = await status(client, ws, so)
    assert (tab["regimes"], tab["lines"], tab["ok"]) == ([], [], True)
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"
    r = await decide(client, ws, so, NLR)
    assert (r.status_code, code(r)) == (422, "export_control_regime_unknown")
    shipment = await shipped(client, ws, so, customer)
    ok(await client.post(DECLARATIONS, json=sb_body(shipment["id"]), headers=ws.headers()), 201)


# ---------------------------------------------------------------- the decisions API


async def test_decisions_need_if_match_to_change_and_are_audited(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    first = ok(await decide(client, ws, so, NLR))
    assert (await decide(client, ws, so, NLR)).status_code == 428
    assert (await decide(client, ws, so, NLR, version=7)).status_code == 412
    lic = await licence(client, ws, customer)
    second = ok(
        await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}, version=1)
    )
    assert (second["id"], second["version"], second["reason"]) == (first["id"], 2, None)
    trail = [a for a in await audits(ws, so["id"]) if "Export controls" in (a.summary or "")]
    assert len(trail) == 2
    assert any(lic["number"] in (a.summary or "") for a in trail)
    decided = [
        e for e in await events(ws, so["id"]) if e.type == "sales_order.export_control_decided"
    ]
    assert len(decided) == 2
    assert {e.payload["licence_id"] for e in decided} == {None, lic["id"]}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"licence_required": False}, "export_control_reason_required"),
        ({"licence_required": True}, "export_control_licence_missing"),
        (
            {"licence_required": False, "reason": "x", "licence_id": str(uuid.uuid4())},
            "export_control_licence_unexpected",
        ),
        ({"licence_required": True, "licence_id": str(uuid.uuid4())}, "licence_not_found"),
    ],
)
async def test_decisions_are_validated(
    client: httpx.AsyncClient,
    ws: Workspace,
    regimes: None,
    body: dict[str, Any],
    expected: str,
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    r = await decide(client, ws, so, body)
    assert (r.status_code, code(r)) == (422, expected)


async def test_decision_paths_and_order_state(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    unknown = await client.put(
        f"{SO}/{so['id']}/lines/{uuid.uuid4()}/export-control/EAR", json=NLR, headers=ws.headers()
    )
    assert unknown.status_code == 404
    regime = await client.put(decision_url(so, regime="REV_Z"), json=NLR, headers=ws.headers())
    assert (regime.status_code, code(regime)) == (422, "export_control_regime_unknown")
    lower = ok(await client.put(decision_url(so, regime="ear"), json=NLR, headers=ws.headers()))
    assert lower["regime"] == "EAR"
    missing = await client.get(f"{SO}/{uuid.uuid4()}/export-control", headers=ws.headers())
    assert missing.status_code == 404
    ok(
        await client.post(
            f"{SO}/{so['id']}/transitions",
            json={"to": "cancelled", "reason": "Buyer withdrew"},
            headers=ws.headers(),
        )
    )
    closed = await decide(client, ws, so, NLR, version=1)
    assert (closed.status_code, code(closed)) == (409, "order_not_open")


async def test_a_changed_classification_or_replaced_draft_lines_need_a_new_decision(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    cls = await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    ok(await decide(client, ws, so, NLR))
    assert (await status(client, ws, so))["ok"] is True
    ok(
        await client.patch(
            f"{API}/products/{pid}/export-controls/{cls['id']}",
            json={"code": "5A992"},
            headers={**ws.headers(), "If-Match": f'W/"{cls["version"]}"'},
        )
    )
    [line] = (await status(client, ws, so))["lines"]
    assert (line["status"], line["code"], line["decision"]["code"]) == (
        "needs_decision",
        "5A992",
        "5A002",
    )
    # Editing a draft's lines replaces them: their decisions go with them.
    current = ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    lines = [
        {
            "product_id": pid,
            "description": "Synthetic encryption module, revised",
            "quantity": "10",
            "unit": "C62",
            "unit_price": "1000.0000",
        }
    ]
    ok(
        await client.patch(
            f"{SO}/{so['id']}",
            json={"lines": lines},
            headers={**ws.headers(), "If-Match": f'W/"{current["version"]}"'},
        )
    )
    [line] = (await status(client, ws, so))["lines"]
    assert (line["status"], line["decision"]) == ("needs_decision", None)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        left = (
            (
                await s.execute(
                    select(ExportControlDecision).where(
                        ExportControlDecision.sales_order_id == uuid.UUID(so["id"])
                    )
                )
            )
            .scalars()
            .all()
        )
    assert left == []


async def test_permissions_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, regimes: None
) -> None:
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{SO}/{so['id']}/export-control", headers=viewer)).status_code == 200
    assert (await decide(client, ws, so, NLR, headers=viewer)).status_code == 403
    sales = await ws.add_member(Role.SALES)
    ok(await decide(client, ws, so, NLR, headers=sales))
    # Another workspace sees nothing of it.
    assert (
        await client.get(f"{SO}/{so['id']}/export-control", headers=other_ws.headers())
    ).status_code == 404
    assert (await decide(client, ws, so, NLR, headers=other_ws.headers())).status_code == 404
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        rows = (await s.execute(select(ExportControlDecision))).scalars().all()
    assert rows == []


async def test_a_licence_of_another_regime_is_refused(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = dataclasses.replace(ear(), code="REV_A", name="Synthetic REV_A regime")

    def two(code: str | None) -> CountryPack:
        pack = lookup(code)
        if pack.code != "IN":
            return pack
        return dataclasses.replace(pack, export_control_regimes=(EAR, second))

    monkeypatch.setattr("app.services.export_controls.get_pack", two)
    monkeypatch.setattr(
        "app.services.export_controls.list_packs", lambda: tuple(two(p.code) for p in list_packs())
    )
    monkeypatch.setattr("app.services.export_controls.evaluation.get_pack", two)
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    # Two regimes: one row per regime, and a problem for each until both are decided.
    assert [p["regime"] for p in problems(await confirm(client, ws, so))] == ["EAR", "REV_A"]
    lic = await licence(client, ws, customer, regime="REV_A")
    r = await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]})
    assert (r.status_code, code(r)) == (422, "licence_regime_mismatch")


# ---------------------------------------------------------------- reads


async def audits(ws: Workspace, subject_id: str) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(subject_id)))
        return list(rows.scalars())


async def events(ws: Workspace, subject_id: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(subject_id))
        )
        return list(rows.scalars())


# ---------------------------------------------------------------- #500 follow-ups (ADR 0455)


async def drawn_order(
    client: httpx.AsyncClient, ws: Workspace, *, used: str = "120000"
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """An AE buyer's order (line 1: 20 x USD 1,000, EAR 5A002) decided on a global licence:
    (buyer, order, licence)."""
    customer = await buyer(client, ws)
    pid = await product(client, ws)
    await classify(client, ws, pid)
    so = await order(client, ws, customer, pid)
    lic = await licence(client, ws, customer, used=used)
    ok(await decide(client, ws, so, {"licence_required": True, "licence_id": lic["id"]}))
    return customer, so, lic


async def test_clearance_drawdowns_are_marked_clearance(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    customer, so, lic = await drawn_order(client, ws)
    shipment = await shipped(client, ws, so, customer)
    await clear_declaration(client, ws, shipment["id"])
    [drawdown] = (await read_licence(client, ws, lic["id"]))["drawdowns"]
    assert drawdown["source"] == "clearance"
    assert drawdown["shipment_line_id"] is not None
    assert drawdown["reversed_at"] is None


async def test_the_give_back_leaves_a_manual_drawdown_alone(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """The hook's reversal (dormant while ADR 0098 refuses cancelling a cleared declaration; the
    declaration is put back to `filed` in SQL as the reversal test above does) gives back only the
    rows it drew: a manual drawdown on the same shipment line stays, and stays used."""
    customer, so, lic = await drawn_order(client, ws)
    shipment = await shipped(client, ws, so, customer)
    decl_id = await clear_declaration(client, ws, shipment["id"])
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "140000.0000"
    # Someone recorded 5,000 more of the licence by hand against the same shipment line.
    await sql(
        ws,
        "INSERT INTO export_licence_drawdowns"
        " (id, tenant_id, licence_id, shipment_id, shipment_line_id, value, currency, source)"
        " SELECT gen_random_uuid(), :t, :lic, :s, sl.id, 5000, 'USD', 'manual'"
        " FROM shipment_lines sl WHERE sl.shipment_id = :s",
        t=str(ws.tenant_id),
        lic=lic["id"],
        s=shipment["id"],
    )
    await sql(
        ws, "UPDATE export_licences SET value_used = value_used + 5000 WHERE id = :id", id=lic["id"]
    )
    assert (await read_licence(client, ws, lic["id"]))["value_used"] == "145000.0000"

    current = ok(await client.get(f"{DECLARATIONS}/{decl_id}", headers=ws.headers()))
    await sql(ws, "UPDATE customs_declarations SET status = 'filed' WHERE id = :id", id=decl_id)
    ok(
        await client.post(
            f"{DECLARATIONS}/{decl_id}/transitions",
            json={"to": "cancelled", "reason": "Wrong exporter"},
            headers={**ws.headers(), "If-Match": f'W/"{current["version"]}"'},
        )
    )
    back = await read_licence(client, ws, lic["id"])
    assert back["value_used"] == "125000.0000"  # only the hook's 20,000 given back
    by_source = {d["source"]: d for d in back["drawdowns"]}
    assert set(by_source) == {"clearance", "manual"}
    assert by_source["clearance"]["reversed_at"] is not None
    assert by_source["manual"]["reversed_at"] is None
    assert by_source["manual"]["shipment_line_id"] == by_source["clearance"]["shipment_line_id"]


async def ship_part(
    client: httpx.AsyncClient,
    ws: Workspace,
    so: dict[str, Any],
    customer: str,
    qty: int,
) -> str:
    """A shipment to AE carrying `qty` pieces of the order's line 1 (USD 1,000 each)."""
    shipment = ok(
        await client.post(
            f"{API}/shipments",
            json={
                "customer_id": customer,
                "destination_country": "AE",
                "origin_country": "IN",
                "pol": "INNSA",
                "pod": "AEJEA",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "advance",
                "sales_order_id": so["id"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    line = so["lines"][0]
    ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/lines",
            json={
                "product_id": line["product_id"],
                "sales_order_line_id": line["id"],
                "description": "Synthetic encryption module",
                "hs_code": "8543.70",
                "quantity": str(qty),
                "quantity_unit": "C62",
                "value_amount": f"{qty * 1000}.00",
                "value_currency": "USD",
            },
            headers=ws.headers(),
        ),
        201,
    )
    return str(shipment["id"])


async def test_a_fully_shipped_line_on_a_used_up_licence_is_ok_on_the_tab(
    client: httpx.AsyncClient, ws: Workspace, regimes: None
) -> None:
    """USD 20,000 left on the licence for the order's 20 x USD 1,000: shipping all 20 uses it
    up, and the line (nothing left to deliver) stays ok. Shipping 15 of 20 on a licence that 15
    uses up leaves 5 to deliver: that line is `licence_insufficient`."""
    customer, so, lic = await drawn_order(client, ws, used="480000")
    assert ok(await confirm(client, ws, so))["status"] == "confirmed"
    await clear_declaration(client, ws, await ship_part(client, ws, so, customer, 20))
    used_up = await read_licence(client, ws, lic["id"])
    assert (used_up["value_used"], used_up["status"]) == ("500000.0000", "exhausted")
    tab = await status(client, ws, so)
    assert [(ln["status"], ln["decision"]["licence_id"]) for ln in tab["lines"]] == [
        ("ok", lic["id"])
    ]
    assert tab["ok"] is True

    customer, part, lic = await drawn_order(client, ws, used="485000")
    await clear_declaration(client, ws, await ship_part(client, ws, part, customer, 15))
    assert (await read_licence(client, ws, lic["id"]))["status"] == "exhausted"
    tab = await status(client, ws, part)
    assert [ln["status"] for ln in tab["lines"]] == ["licence_insufficient"]
    assert tab["ok"] is False
