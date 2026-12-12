"""Export licences and end-user statements (ECL-01, ECL-02; #115, ADR 0284) through the API: CRUD
with balances and a computed status, the register's filters and search, end-user statements with
their documents, permissions, tenant isolation, a member's entity scope, audit and events,
If-Match and idempotency. Regimes are synthetic (tests/services/export_controls/regimes.py)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.export_controls import ExportLicence, ExportLicenceDrawdown
from tests.integration.conftest import Workspace
from tests.integration.export_controls.test_classifications_api import (
    API,
    audits,
    code,
    enable,
    events,
    match,
    of_type,
    ok,
    product,
    sys_ctx,
    upload,
    with_fake_uploads,
)
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.records.conftest import party, shipment
from tests.services.export_controls.regimes import DEFAULT, use_regimes

pytestmark = pytest.mark.asyncio

LICENCES = f"{API}/export-licences"
NOW = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _regimes(monkeypatch: pytest.MonkeyPatch) -> None:
    use_regimes(monkeypatch, DEFAULT)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    return with_fake_uploads(app)


def body(**kw: Any) -> dict[str, Any]:
    return {
        "regime": "EAR",
        "authority": "BIS",
        "number": f"D{uuid.uuid4().hex[:7].upper()}",
        "kind": "individual",
        "valid_from": "2026-01-01",
        "valid_to": "2027-12-31",
        "currency": "USD",
        "value_cap": "250000",
        "quantity_cap": "1200",
        "quantity_unit": "C62",
        "countries": ["DE", "FR"],
        "end_users": [{"name": "Synthetic Networks GmbH", "country": "DE"}],
        "items": [{"code": "5A002"}],
        **kw,
    }


async def create(
    client: httpx.AsyncClient, ws: Workspace, headers: dict[str, str] | None = None, **kw: Any
) -> httpx.Response:
    return await client.post(LICENCES, json=body(**kw), headers=headers or ws.headers())


async def licence(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    data: dict[str, Any] = ok(await create(client, ws, **kw), 201)
    return data


async def draw(
    client: httpx.AsyncClient,
    ws: Workspace,
    licence_id: str,
    *,
    value: str | None,
    quantity: str | None,
) -> None:
    """What the checks ticket's drawdown service will do: a drawdown row plus the used amounts."""
    ship = await shipment(client, ws)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            ExportLicenceDrawdown(
                tenant_id=ws.tenant_id,
                licence_id=uuid.UUID(licence_id),
                shipment_id=uuid.UUID(ship["id"]),
                value=Decimal(value) if value else None,
                currency="USD" if value else None,
                quantity=Decimal(quantity) if quantity else None,
            )
        )
        await s.execute(
            update(ExportLicence)
            .where(ExportLicence.id == uuid.UUID(licence_id))
            .values(
                value_used=ExportLicence.value_used + Decimal(value or 0),
                quantity_used=ExportLicence.quantity_used + Decimal(quantity or 0),
            )
        )


# ---------------------------------------------------------------- AC4


async def test_ac4_create_and_read_with_balances_and_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    doc = await upload(client, ws)
    end_user = await party(client, ws)
    with clock.frozen_at(NOW):
        r = await create(
            client,
            ws,
            items=[{"code": "5A002", "product_id": p["id"]}],
            end_users=[
                {"name": "Synthetic Networks GmbH", "country": "DE", "party_id": end_user["id"]}
            ],
            document_id=doc,
        )
        made = ok(r, 201)
        assert r.headers["etag"] == 'W/"1"'
        assert (made["regime"], made["kind"], made["status"]) == ("EAR", "individual", "valid")
        assert (made["value_cap"], made["value_used"], made["value_balance"]) == (
            "250000.0000",
            "0.0000",
            "250000.0000",
        )
        assert made["quantity_balance"] == "1200.0000"
        assert made["drawdowns"] == []
        assert made["countries"] == ["DE", "FR"]
        assert made["document_id"] == doc
        fetched = ok(await client.get(f"{LICENCES}/{made['id']}", headers=ws.headers()))
    assert fetched["id"] == made["id"]
    default_entity = ok(await client.get(f"{API}/entities", headers=ws.headers()))["items"]
    assert made["entity_id"] == next(e["id"] for e in default_entity if e["is_default"])


async def test_ac4_status_expired_not_yet_valid_and_exhausted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws, valid_from="2026-06-01", valid_to="2026-12-31")
    lid = made["id"]
    for at, status in (
        (datetime(2026, 5, 31, 6, 0, tzinfo=UTC), "not_yet_valid"),
        (datetime(2026, 12, 31, 6, 0, tzinfo=UTC), "valid"),
        (datetime(2027, 1, 1, 6, 0, tzinfo=UTC), "expired"),
    ):
        with clock.frozen_at(at):
            assert (
                ok(await client.get(f"{LICENCES}/{lid}", headers=ws.headers()))["status"] == status
            )
    await draw(client, ws, lid, value="100000", quantity=None)
    with clock.frozen_at(NOW):
        part = ok(await client.get(f"{LICENCES}/{lid}", headers=ws.headers()))
        assert (part["status"], part["value_balance"]) == ("valid", "150000.0000")
        assert [d["value"] for d in part["drawdowns"]] == ["100000.0000"]
        await draw(client, ws, lid, value="150000", quantity="10")
        used = ok(await client.get(f"{LICENCES}/{lid}", headers=ws.headers()))
    assert (used["status"], used["value_balance"], used["quantity_balance"]) == (
        "exhausted",
        "0.0000",
        "1190.0000",
    )
    assert len(used["drawdowns"]) == 2
    # Quantity alone also exhausts it.
    other = await licence(client, ws, value_cap=None, quantity_cap="10")
    await draw(client, ws, other["id"], value=None, quantity="10")
    with clock.frozen_at(NOW):
        assert (
            ok(await client.get(f"{LICENCES}/{other['id']}", headers=ws.headers()))["status"]
            == "exhausted"
        )
    # A licence drawn against stays until the drawdowns are reversed.
    r = await client.delete(f"{LICENCES}/{lid}", headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (409, "licence_has_drawdowns")


async def test_ac4_used_amounts_are_not_writable(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    r = await create(client, ws, value_used="10")
    assert r.status_code == 422, r.text
    r = await client.patch(
        f"{LICENCES}/{made['id']}", json={"value_used": "10"}, headers=match(ws.headers(), 1)
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    ("kw", "status", "error"),
    [
        ({"regime": "XYZ"}, 422, "export_control_regime_unknown"),
        # Not the shape of a regime code: still the ticket's code, not a schema error.
        ({"regime": "not a regime"}, 422, "export_control_regime_unknown"),
        ({"regime": "EAR-1"}, 422, "export_control_regime_unknown"),
        ({"regime": "JP_ETCO"}, 422, "export_control_regime_unknown"),
        ({"items": [{"code": "BAD"}]}, 422, "export_control_code_invalid"),
        ({"currency": "JPY", "value_cap": "100.50"}, 422, "amount_precision"),
        ({"document_id": str(uuid.uuid4())}, 422, "document_not_found"),
        ({"items": [{"product_id": str(uuid.uuid4())}]}, 422, "product_not_found"),
        ({"end_users": [{"name": "X", "party_id": str(uuid.uuid4())}]}, 422, "party_not_found"),
        ({"entity_id": str(uuid.uuid4())}, 422, "entity_not_found"),
        ({"kind": "general"}, 422, None),
        ({"value_cap": "10", "currency": None}, 422, None),
    ],
)
async def test_ac4_validation(
    client: httpx.AsyncClient, ws: Workspace, kw: dict[str, Any], status: int, error: str | None
) -> None:
    await enable(client, ws, "US")
    r = await create(client, ws, **kw)
    assert r.status_code == status, r.text
    if error:
        assert code(r) == error


async def test_ac4_a_general_licence_and_the_holders_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # No pack enabled: EAR is unknown for the default (IN) entity...
    r = await create(client, ws)
    assert (r.status_code, code(r)) == (422, "export_control_regime_unknown")
    # ...but a Japanese holder's own pack states JP_ETCO.
    tokyo = await dubai_entity(
        client, ws, code="TYO", country="JP", base_currency="JPY", timezone="Asia/Tokyo"
    )
    made = await licence(
        client,
        ws,
        entity_id=tokyo["id"],
        regime="JP_ETCO",
        authority="METI",
        kind="general",
        general_name="Synthetic general bulk licence",
        currency="JPY",
        value_cap="1000000",
        items=[{"code": "2(1)"}],
    )
    assert (made["regime"], made["kind"], made["entity_id"]) == ("JP_ETCO", "general", tokyo["id"])


async def test_ac4_a_licence_number_is_unique_per_regime(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws, number="D777001")
    r = await create(client, ws, number="D777001")
    assert (r.status_code, code(r)) == (409, "licence_number_exists")
    ok(await create(client, ws, number="D777001", regime="REV_A", items=[]), 201)
    # Archived numbers stay taken (the number is the authority's).
    ok(await client.delete(f"{LICENCES}/{made['id']}", headers=match(ws.headers(), 1)), 204)
    r = await create(client, ws, number="D777001")
    assert (r.status_code, code(r)) == (409, "licence_number_exists")


async def test_ac4_list_filters_search_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    old = await licence(client, ws, number="D100001", valid_to="2026-06-30")
    ogel = await licence(
        client,
        ws,
        number="G200002",
        kind="general",
        general_name="Synthetic OGEL Dual-Use",
        regime="REV_A",
        items=[],
    )
    current = await licence(
        client,
        ws,
        number="D300003",
        end_users=[{"name": "Nordic Radio Synthetic AB", "country": "SE"}],
    )
    with clock.frozen_at(NOW):
        everything = ok(await client.get(LICENCES, headers=ws.headers()))
        assert [i["id"] for i in everything["items"]] == [current["id"], ogel["id"], old["id"]]
        by_regime = ok(await client.get(LICENCES, params={"regime": "ear"}, headers=ws.headers()))
        assert {i["id"] for i in by_regime["items"]} == {current["id"], old["id"]}
        valid = ok(
            await client.get(LICENCES, params={"valid_on": "2026-12-03"}, headers=ws.headers())
        )
        assert {i["id"] for i in valid["items"]} == {current["id"], ogel["id"]}
        for q, expected in (("ogel", ogel), ("nordic", current), ("d1000", old)):
            found = ok(await client.get(LICENCES, params={"q": q}, headers=ws.headers()))
            assert [i["id"] for i in found["items"]] == [expected["id"]], q
        # Pages with a search walk the register and keep going from the last match.
        first = ok(await client.get(LICENCES, params={"q": "D", "limit": 2}, headers=ws.headers()))
        # "d" is in every number, or in the OGEL's name ("Dual-Use").
        assert [i["id"] for i in first["items"]] == [current["id"], ogel["id"]]
        assert first["next_cursor"] is not None
        rest = ok(
            await client.get(
                LICENCES,
                params={"q": "d", "limit": 2, "cursor": first["next_cursor"]},
                headers=ws.headers(),
            )
        )
        assert ([i["id"] for i in rest["items"]], rest["next_cursor"]) == ([old["id"]], None)
        plain = ok(await client.get(LICENCES, params={"limit": 1}, headers=ws.headers()))
        assert len(plain["items"]) == 1
        assert plain["next_cursor"] is not None


async def test_ac4_patch_with_if_match_and_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    target = f"{LICENCES}/{made['id']}"
    assert (
        await client.patch(target, json={"valid_to": "2028-06-30"}, headers=ws.headers())
    ).status_code == 428
    r = await client.patch(target, json={"valid_to": "2028-06-30"}, headers=match(ws.headers(), 7))
    assert r.status_code == 412, r.text
    r = await client.patch(target, json={"valid_to": "2025-01-01"}, headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (422, "validity_order")
    r = await client.patch(target, json={"currency": None}, headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (422, "value_cap_currency")
    r = await client.patch(target, json={"authority": None}, headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (422, "value_required")
    r = await client.patch(target, json={"items": [{"code": "x"}]}, headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (422, "export_control_code_invalid")
    r = await client.patch(
        target,
        json={"valid_to": "2028-06-30", "countries": None, "value_cap": "300000"},
        headers=match(ws.headers(), 1),
    )
    changed = ok(r)
    assert r.headers["etag"] == 'W/"2"'
    assert (changed["valid_to"], changed["countries"], changed["value_balance"]) == (
        "2028-06-30",
        [],
        "300000.0000",
    )
    # Once value is drawn, the currency is fixed.
    await draw(client, ws, made["id"], value="10", quantity=None)
    r = await client.patch(target, json={"currency": "EUR"}, headers=match(ws.headers(), 2))
    assert (r.status_code, code(r)) == (422, "currency_locked")

    fresh = await licence(client, ws)
    ok(await client.delete(f"{LICENCES}/{fresh['id']}", headers=match(ws.headers(), 1)), 204)
    archived = ok(await client.get(f"{LICENCES}/{fresh['id']}", headers=ws.headers()))
    assert archived["archived_at"] is not None
    listed = ok(await client.get(LICENCES, headers=ws.headers()))["items"]
    assert fresh["id"] not in {i["id"] for i in listed}
    with_archived = ok(
        await client.get(LICENCES, params={"include_archived": True}, headers=ws.headers())
    )["items"]
    assert fresh["id"] in {i["id"] for i in with_archived}
    r = await client.patch(
        f"{LICENCES}/{fresh['id']}", json={"authority": "X"}, headers=match(ws.headers(), 2)
    )
    assert (r.status_code, code(r)) == (409, "subject_archived")

    trail = await events(ws, made["id"])
    assert len(of_type(trail, "export_licence.created")) == 1
    assert len(of_type(trail, "export_licence.changed")) == 1
    assert of_type(trail, "export_licence.changed")[0].payload["fields"] == [
        "countries",
        "valid_to",
        "value_cap",
    ]
    assert len(of_type(await events(ws, fresh["id"]), "export_licence.archived")) == 1
    assert {a.action for a in await audits(ws, made["id"])} >= {"create", "update"}
    assert {a.action for a in await audits(ws, fresh["id"])} >= {"create", "archive"}


# ---------------------------------------------------------------- AC5


async def test_ac5_end_user_statements_attach_to_a_licence_with_a_document(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    end_user = await party(client, ws, "Synthetic Networks GmbH")
    doc = await upload(client, ws)
    statements = f"{LICENCES}/{made['id']}/end-user-statements"
    r = await client.post(
        statements,
        json={
            "party_id": end_user["id"],
            "document_id": doc,
            "signed_on": "2026-11-01",
            "valid_to": "2027-10-31",
        },
        headers=ws.headers(),
    )
    statement = ok(r, 201)
    assert (statement["licence_id"], statement["party_id"], statement["document_id"]) == (
        made["id"],
        end_user["id"],
        doc,
    )
    listed = ok(await client.get(statements, headers=ws.headers()))["items"]
    assert [s["id"] for s in listed] == [statement["id"]]

    for bad, error in (
        ({"party_id": end_user["id"], "document_id": str(uuid.uuid4())}, "document_not_found"),
        ({"party_id": str(uuid.uuid4()), "document_id": doc}, "party_not_found"),
        (
            {
                "party_id": end_user["id"],
                "document_id": doc,
                "signed_on": "2026-11-01",
                "valid_to": "2026-10-01",
            },
            "validity_order",
        ),
    ):
        r = await client.post(statements, json=bad, headers=ws.headers())
        assert (r.status_code, code(r)) == (422, error)
    assert (
        await client.post(statements, json={"party_id": end_user["id"]}, headers=ws.headers())
    ).status_code == 422

    ok(await client.delete(f"{statements}/{statement['id']}", headers=ws.headers()), 204)
    assert ok(await client.get(statements, headers=ws.headers()))["items"] == []
    r = await client.delete(f"{statements}/{statement['id']}", headers=ws.headers())
    assert (r.status_code, code(r)) == (409, "subject_archived")
    assert (
        await client.delete(f"{statements}/{uuid.uuid4()}", headers=ws.headers())
    ).status_code == 404
    changes = of_type(await events(ws, made["id"]), "export_licence.changed")
    assert {e.payload["change"] for e in changes} == {
        "end_user_statement_added",
        "end_user_statement_archived",
    }
    # A statement can't go on an archived licence.
    ok(await client.delete(f"{LICENCES}/{made['id']}", headers=match(ws.headers(), 1)), 204)
    r = await client.post(
        statements, json={"party_id": end_user["id"], "document_id": doc}, headers=ws.headers()
    )
    assert (r.status_code, code(r)) == (409, "subject_archived")


# ---------------------------------------------------------------- AC7


async def test_ac7_trade_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    end_user = await party(client, ws)
    doc = await upload(client, ws)
    statements = f"{LICENCES}/{made['id']}/end-user-statements"
    for role in (Role.VIEWER, Role.FINANCE):
        headers = await ws.add_member(role)
        assert (await client.get(LICENCES, headers=headers)).status_code == 200
        assert (await client.get(f"{LICENCES}/{made['id']}", headers=headers)).status_code == 200
        assert (await client.get(statements, headers=headers)).status_code == 200
        assert (await create(client, ws, headers=headers)).status_code == 403, role
        r = await client.patch(
            f"{LICENCES}/{made['id']}", json={"authority": "X"}, headers=match(headers, 1)
        )
        assert r.status_code == 403, role
        r = await client.delete(f"{LICENCES}/{made['id']}", headers=match(headers, 1))
        assert r.status_code == 403, role
        r = await client.post(
            statements, json={"party_id": end_user["id"], "document_id": doc}, headers=headers
        )
        assert r.status_code == 403, role
        r = await client.get(LICENCES, params={"include_archived": True}, headers=headers)
        assert r.status_code == 403, role
    ops = await ws.add_member(Role.OPERATIONS)
    ok(await create(client, ws, headers=ops), 201)
    ok(
        await client.post(
            statements, json={"party_id": end_user["id"], "document_id": doc}, headers=ops
        ),
        201,
    )


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await enable(client, ws, "US")
    await enable(client, other_ws, "US")
    made = await licence(client, ws, number="D555001")
    foreign = other_ws.headers()
    assert ok(await client.get(LICENCES, headers=foreign))["items"] == []
    assert (await client.get(f"{LICENCES}/{made['id']}", headers=foreign)).status_code == 404
    r = await client.patch(
        f"{LICENCES}/{made['id']}", json={"authority": "X"}, headers=match(foreign, 1)
    )
    assert r.status_code == 404, r.text
    assert (
        await client.delete(f"{LICENCES}/{made['id']}", headers=match(foreign, 1))
    ).status_code == 404
    statements = f"{LICENCES}/{made['id']}/end-user-statements"
    assert (await client.get(statements, headers=foreign)).status_code == 404
    # The same number is theirs to use; our document and parties are not.
    ok(await create(client, other_ws, number="D555001"), 201)
    r = await create(client, other_ws, document_id=await upload(client, ws))
    assert (r.status_code, code(r)) == (422, "document_not_found")
    assert ok(await client.get(f"{LICENCES}/{made['id']}", headers=ws.headers()))["version"] == 1


async def test_ac7_a_member_limited_to_one_entity_sees_only_its_licences(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    dxb = await dubai_entity(client, ws)
    home = await licence(client, ws, number="D600001")
    dubai = await licence(client, ws, number="D600002", entity_id=dxb["id"])
    ops, member_id = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = ok(await client.get(LICENCES, headers=ops))
    assert [i["id"] for i in listed["items"]] == [dubai["id"]]
    assert (
        ok(await client.get(LICENCES, params={"q": "D6000"}, headers=ops))["items"][0]["id"]
        == dubai["id"]
    )
    assert (await client.get(f"{LICENCES}/{home['id']}", headers=ops)).status_code == 404
    r = await client.patch(
        f"{LICENCES}/{home['id']}", json={"authority": "X"}, headers=match(ops, 1)
    )
    assert r.status_code == 404, r.text
    r = await create(client, ws, headers=ops, entity_id=home["entity_id"])
    assert (r.status_code, code(r)) == (403, "entity_forbidden")
    ok(await create(client, ws, headers=ops, entity_id=dxb["id"]), 201)
    assert len(ok(await client.get(LICENCES, headers=ws.headers()))["items"]) == 3


async def test_ac7_idempotency_key_replays_the_create(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    headers = {**ws.headers(), "Idempotency-Key": f"lic-{uuid.uuid4()}"}
    payload = body()
    first = ok(await client.post(LICENCES, json=payload, headers=headers), 201)
    again = ok(await client.post(LICENCES, json=payload, headers=headers), 201)
    assert again == first
    assert len(ok(await client.get(LICENCES, headers=ws.headers()))["items"]) == 1
    assert len(of_type(await events(ws, first["id"]), "export_licence.created")) == 1


async def test_ac5_idempotency_key_replays_an_end_user_statement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    end_user = await party(client, ws)
    doc = await upload(client, ws)
    statements = f"{LICENCES}/{made['id']}/end-user-statements"
    headers = {**ws.headers(), "Idempotency-Key": f"eus-{uuid.uuid4()}"}
    payload = {"party_id": end_user["id"], "document_id": doc}
    first = ok(await client.post(statements, json=payload, headers=headers), 201)
    again = ok(await client.post(statements, json=payload, headers=headers), 201)
    assert again == first
    assert [s["id"] for s in ok(await client.get(statements, headers=ws.headers()))["items"]] == [
        first["id"]
    ]
    added = [
        e
        for e in of_type(await events(ws, made["id"]), "export_licence.changed")
        if e.payload.get("change") == "end_user_statement_added"
    ]
    assert len(added) == 1


async def test_ac7_a_member_limited_to_one_entity_cant_reach_other_entities_statements(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    dxb = await dubai_entity(client, ws)
    home = await licence(client, ws, number="D610001")
    dubai = await licence(client, ws, number="D610002", entity_id=dxb["id"])
    end_user = await party(client, ws)
    doc = await upload(client, ws)
    statement = ok(
        await client.post(
            f"{LICENCES}/{home['id']}/end-user-statements",
            json={"party_id": end_user["id"], "document_id": doc},
            headers=ws.headers(),
        ),
        201,
    )
    ops, member_id = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    theirs = f"{LICENCES}/{home['id']}/end-user-statements"
    assert (await client.get(theirs, headers=ops)).status_code == 404
    r = await client.post(
        theirs, json={"party_id": end_user["id"], "document_id": doc}, headers=ops
    )
    assert r.status_code == 404, r.text
    assert (await client.delete(f"{theirs}/{statement['id']}", headers=ops)).status_code == 404
    # Nothing changed on the other entity's licence; their own licence takes statements.
    assert [s["id"] for s in ok(await client.get(theirs, headers=ws.headers()))["items"]] == [
        statement["id"]
    ]
    ok(
        await client.post(
            f"{LICENCES}/{dubai['id']}/end-user-statements",
            json={"party_id": end_user["id"], "document_id": doc},
            headers=ops,
        ),
        201,
    )


# ---------------------------------------------------------------- #500 (ADR 0455)


async def test_a_drawdown_s_source_defaults_to_manual_and_is_checked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    made = await licence(client, ws)
    await draw(client, ws, made["id"], value="1000", quantity=None)
    [drawdown] = ok(await client.get(f"{LICENCES}/{made['id']}", headers=ws.headers()))["drawdowns"]
    assert drawdown["source"] == "manual"
    ship = await shipment(client, ws)

    async def write(source: str) -> None:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            s.add(
                ExportLicenceDrawdown(
                    tenant_id=ws.tenant_id,
                    licence_id=uuid.UUID(made["id"]),
                    shipment_id=uuid.UUID(ship["id"]),
                    value=Decimal("10"),
                    currency="USD",
                    source=source,
                )
            )
            await s.flush()

    with pytest.raises(IntegrityError, match="ck_export_licence_drawdowns_source_known"):
        await write("imported")
    await write("clearance")  # the two known writers are accepted
    sources = [
        d["source"]
        for d in ok(await client.get(f"{LICENCES}/{made['id']}", headers=ws.headers()))["drawdowns"]
    ]
    assert sorted(sources) == ["clearance", "manual"]


async def test_search_matches_end_users_and_item_codes_in_sql(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    nordic = await licence(
        client,
        ws,
        number="D710001",
        end_users=[
            {"name": "Synthetic Networks GmbH", "country": "DE"},
            {"name": "Nordic Radio Synthetic AB", "country": "SE"},
        ],
        items=[{"code": "5A002"}, {"code": "5D002"}],
    )
    bafa = await licence(client, ws, number="D710002", authority="Synthetic BAFA Office")
    ogel = await licence(
        client,
        ws,
        number="G710003",
        kind="general",
        general_name="Synthetic OGEL Dual-Use",
        regime="REV_A",
        items=[],
    )
    for q, expected in (
        ("NORDIC radio", [nordic]),  # an end user's name (the second one), any case
        ("5d002", [nordic]),  # an item code
        ("bafa", [bafa]),  # the authority
        ("ogel dual", [ogel]),  # the general licence's name
        ("d710002", [bafa]),  # the number
        ("5A002", [bafa, nordic]),  # in both (newest first)
        ("Zebra", []),
    ):
        found = ok(await client.get(LICENCES, params={"q": q}, headers=ws.headers()))
        assert [i["id"] for i in found["items"]] == [e["id"] for e in expected], q
        assert found["next_cursor"] is None


async def test_search_treats_like_wildcards_literally(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    await licence(client, ws, number="D2100001", authority="BIS 1000 review")
    percent = await licence(client, ws, number="D2200002", authority="BIS 100% review")
    under = await licence(
        client,
        ws,
        number="D2300003",
        end_users=[{"name": "Synthetic_Ltd", "country": "DE"}],
    )
    for q, expected in (("D_1", []), ("100%", [percent]), ("c_L", [under]), ("%", [percent])):
        found = ok(await client.get(LICENCES, params={"q": q}, headers=ws.headers()))
        assert [i["id"] for i in found["items"]] == [e["id"] for e in expected], q


async def test_a_limited_member_pages_only_its_entities_licences(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    dxb = await dubai_entity(client, ws)
    # Interleaved: the member's licences are not next to each other in the register.
    await licence(client, ws, number="D800001")
    older = await licence(client, ws, number="D800002", entity_id=dxb["id"])
    await licence(client, ws, number="D800003")
    newer = await licence(client, ws, number="D800004", entity_id=dxb["id"])
    await licence(client, ws, number="D800005")
    ops, member_id = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    for params in ({}, {"q": "D8000"}):
        first = ok(await client.get(LICENCES, params={**params, "limit": 1}, headers=ops))
        assert [i["id"] for i in first["items"]] == [newer["id"]], params
        assert first["next_cursor"] is not None
        rest = ok(
            await client.get(
                LICENCES,
                params={**params, "limit": 1, "cursor": first["next_cursor"]},
                headers=ops,
            )
        )
        assert ([i["id"] for i in rest["items"]], rest["next_cursor"]) == ([older["id"]], None)
