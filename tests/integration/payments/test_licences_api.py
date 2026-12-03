"""Duty-relief licences over HTTP (ADR 0376, LIC-01 to LIC-03): recording an authorisation under a
pack's relief programme with its import entitlements, validation codes, import and export links
with usage derived from them (unit conversion, over-entitlement accepted and flagged), edits with
If-Match, archiving, list filters and paging, an EU inward processing authorisation (not
India-only), tenant isolation on all three tables and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.relief import (
    ReliefAuthorisation,
    ReliefAuthorisationItem,
    ReliefAuthorisationLink,
)
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, if_match, ok

LICENCES = f"{API}/licences"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def aa_body(**kw: Any) -> dict[str, Any]:
    """India Advance Authorisation with two input items (synthetic)."""
    return {
        "number": f"03100{uuid.uuid4().int % 100000:05d}",
        "programme_code": "ADVANCE_AUTHORISATION",
        "issued_on": "2026-10-01",
        "import_valid_until": "2027-09-30",
        "eo_due_on": "2028-03-31",
        "currency": "USD",
        "duty_saved": "42000.00",
        "eo_required_value": "350000.00",
        "items": [
            {
                "description": "Sorbitol 70%",
                "hs_code": "29054400",
                "unit": "KGM",
                "allowed_quantity": "10000",
                "allowed_value": "12000.00",
            },
            {
                "description": "Glycerine IP grade",
                "hs_code": "29054500",
                "unit": "KGM",
                "allowed_quantity": "5000",
                "allowed_value": "8000.00",
            },
        ],
        **kw,
    }


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    body = aa_body(**kw)
    return ok(await client.post(LICENCES, json=body, headers=headers or ws.headers()), code)


async def refused(r: httpx.Response, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    assert r.json()["details"]["code"] == code, r.text


async def link(
    client: httpx.AsyncClient,
    ws: Workspace,
    lic: dict[str, Any],
    headers: dict[str, str] | None = None,
    **body: Any,
) -> httpx.Response:
    return await client.post(
        f"{LICENCES}/{lic['id']}/links",
        json=body,
        headers=if_match(headers or ws.headers(), lic["version"]),
    )


def import_line(item: dict[str, Any], quantity: str, value: str, **kw: Any) -> dict[str, Any]:
    return {
        "kind": "import",
        "document_ref": "BE-7654321",
        "document_date": "2026-11-05",
        "line_no": 1,
        "item_id": item["id"],
        "quantity": quantity,
        "value": value,
        **kw,
    }


def export_line(value: str, **kw: Any) -> dict[str, Any]:
    return {
        "kind": "export",
        "document_ref": "SB-2468101",
        "document_date": "2026-11-20",
        "line_no": 1,
        "value": value,
        **kw,
    }


# ---------------------------------------------------------------- AC1


async def test_ac1_create_advance_authorisation_with_two_items(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(LICENCES, json=aa_body(number="0310000001"), headers=ws.headers())
    lic = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert lic["number"] == "0310000001"
    assert lic["pack_code"] == "IN"
    assert lic["programme_code"] == "ADVANCE_AUTHORISATION"
    assert lic["programme_name"] == "Advance Authorisation"
    assert lic["authorisation_label"] == "Advance Authorisation number"
    assert (lic["status"], lic["status_label"]) == ("active", "Active")
    assert lic["eo_due_on"] == "2028-03-31"
    assert lic["duty_saved"] == "42000.0000"
    assert lic["eo_required_value"] == "350000.0000"
    assert lic["eo_fulfilled_value"] == "0.0000"
    assert lic["eodc_ref"] is None
    assert lic["warnings"] == []
    assert lic["links"] == []
    assert lic["amounts_visible"] is True
    assert lic["version"] == 1
    assert [i["line_no"] for i in lic["items"]] == [1, 2]
    first = lic["items"][0]
    assert first["unit"] == "KGM"
    assert first["allowed_quantity"] == "10000.0000"
    assert first["allowed_value"] == "12000.0000"
    for item in lic["items"]:
        assert (item["used_quantity"], item["used_value"], item["warnings"]) == (
            "0.0000",
            "0.0000",
            [],
        )
    shown = ok(await client.get(f"{LICENCES}/{lic['id']}", headers=ws.headers()))
    assert shown == lic

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(
                select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(lic["id"]))
            )
        ).scalars()
        (event,) = list(events)
        audit = (
            await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(lic["id"])))
        ).scalar_one()
    assert event.type == "licence.created"
    assert event.payload["claims_linked"] == 0
    assert "42000" not in str(event.payload)  # no amounts in the activity feed
    assert audit.summary == "Advance Authorisation 0310000001 recorded"


async def test_ac1_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = aa_body()
    headers = {**ws.headers(), "Idempotency-Key": "lic-create-1"}
    first = ok(await client.post(LICENCES, json=body, headers=headers), 201)
    again = ok(await client.post(LICENCES, json=body, headers=headers), 201)
    assert again["id"] == first["id"]
    assert len(ok(await client.get(LICENCES, headers=ws.headers()))["items"]) == 1


async def test_ac1_programme_code_and_pack_are_normalised(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, programme_code="epcg", pack_code="in")
    assert (lic["pack_code"], lic["programme_code"]) == ("IN", "EPCG")
    assert lic["programme_name"] == "Export Promotion Capital Goods"
    assert lic["authorisation_label"] is None  # no relief terms in the pack yet


# ---------------------------------------------------------------- AC2 and validation


async def test_ac2_programme_must_be_a_relief_programme_of_the_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for kw in (
        {"programme_code": "RODTEP"},  # an incentive, not a relief
        {"programme_code": "IGST_REFUND"},  # a refund
        {"programme_code": "NO_SUCH_SCHEME"},
        {"programme_code": "INWARD_PROCESSING"},  # EU's, not India's
        {"programme_code": "ADVANCE_AUTHORISATION", "pack_code": "ZZ"},  # unknown pack
    ):
        r = await client.post(LICENCES, json=aa_body(**kw), headers=ws.headers())
        await refused(r, 422, "programme_not_relief")
    assert ok(await client.get(LICENCES, headers=ws.headers()))["items"] == []


async def test_create_validation_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    cases: list[tuple[dict[str, Any], str]] = [
        ({"import_valid_until": "2026-09-30"}, "licence_dates"),
        ({"eo_due_on": "2026-09-01"}, "licence_dates"),
        ({"currency": "XAU"}, "licence_currency"),
        ({"currency": "US"}, "licence_currency"),
        ({"duty_saved": "10.123"}, "amount_precision"),
        (
            {"items": [{"description": "x", "unit": "ZZZ", "allowed_value": "1"}]},
            "unit_unknown",
        ),
        (
            {"items": [{"description": "x", "unit": "KGM", "allowed_value": "1.001"}]},
            "amount_precision",
        ),
    ]
    for kw, code in cases:
        r = await client.post(LICENCES, json=aa_body(**kw), headers=ws.headers())
        await refused(r, 422, code)
    # Request validation: floats, negative values, no items.
    for kw in (
        {"duty_saved": 10.5},
        {"eo_required_value": "-1"},
        {"items": []},
        {"items": [{"description": "x", "unit": "KGM", "allowed_value": "1", "x": 1}]},
        {"scheme": "advance_authorisation"},
    ):
        r = await client.post(LICENCES, json=aa_body(**kw), headers=ws.headers())
        assert r.status_code == 422, kw


async def test_number_is_unique_per_programme_among_live_licences(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, number="0310000002")
    r = await client.post(LICENCES, json=aa_body(number="0310000002"), headers=ws.headers())
    await refused(r, 409, "licence_exists")
    # Another programme may use the same number.
    other = await create(client, ws, number="0310000002", programme_code="EPCG")
    assert other["programme_code"] == "EPCG"
    # Once archived, the number can be recorded again.
    r = await client.delete(f"{LICENCES}/{lic['id']}", headers=if_match(ws.headers(), 1))
    assert r.status_code == 204
    again = await create(client, ws, number="0310000002")
    assert again["id"] != lic["id"]


# ---------------------------------------------------------------- AC3


async def test_ac3_usage_and_fulfilment_are_derived_from_links(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    sorbitol = lic["items"][0]
    r = await link(client, ws, lic, **import_line(sorbitol, "4000", "4800.00", unit="KGM"))
    lic = ok(r, 201)
    assert r.headers["ETag"] == 'W/"2"'
    item = lic["items"][0]
    assert (item["used_quantity"], item["used_value"]) == ("4000.0000", "4800.0000")
    assert lic["items"][1]["used_quantity"] == "0.0000"
    assert lic["warnings"] == []

    lic = ok(await link(client, ws, lic, **export_line("25000.00")), 201)
    assert lic["eo_fulfilled_value"] == "25000.0000"
    assert lic["version"] == 3
    kinds = [(lk["kind"], lk["source"], lk["line_no"]) for lk in lic["links"]]
    assert kinds == [("import", "manual", 1), ("export", "manual", 1)]
    imported = lic["links"][0]
    assert (imported["quantity"], imported["unit"], imported["value"]) == (
        "4000.0000",
        "KGM",
        "4800.0000",
    )
    assert imported["item_id"] == sorbitol["id"]

    # 7 tonnes more: converted to the item's unit; 11,000 KGM is past the 10,000 allowed.
    r = await link(
        client,
        ws,
        lic,
        **import_line(sorbitol, "7", "8400.00", unit="TNE", document_ref="BE-7654322"),
    )
    lic = ok(r, 201)
    item = lic["items"][0]
    assert (item["used_quantity"], item["used_value"]) == ("11000.0000", "13200.0000")
    assert item["warnings"] == ["over_entitlement"]
    assert lic["items"][1]["warnings"] == []
    assert lic["warnings"] == ["over_entitlement"]
    # Links are listed by document date.
    tonnes = next(lk for lk in lic["links"] if lk["document_ref"] == "BE-7654322")
    assert (tonnes["quantity"], tonnes["unit"]) == ("7000.0000", "KGM")

    async with tenant_session(ctx(ws), ws.sessions) as s:
        entries = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.subject_id == uuid.UUID(lic["id"]))
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    last = entries[-1]
    assert last.changes is not None
    assert last.changes["quantity_entered"]["to"] == "7 TNE"
    assert last.changes["quantity"]["to"] == "7000 KGM"


async def test_ac3_over_value_alone_is_flagged_and_value_only_items_work(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        items=[
            {"description": "Capital goods: moulding press", "unit": "C62", "allowed_value": "500"}
        ],
    )
    item = lic["items"][0]
    assert item["allowed_quantity"] is None
    lic = ok(
        await link(client, ws, lic, **import_line(item, "1", "600.00", unit="C62")),
        201,
    )
    assert lic["items"][0]["warnings"] == ["over_entitlement"]
    lic = ok(
        await link(
            client,
            ws,
            lic,
            **{**import_line(item, "1", "1"), "quantity": None, "document_ref": "BE-2"},
        ),
        201,
    )
    assert lic["links"][-1]["quantity"] is None
    assert lic["items"][0]["used_value"] == "601.0000"


async def test_links_list_is_paged(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws)
    for n in range(3):
        lic = ok(
            await link(
                client,
                ws,
                lic,
                **export_line("100.00", document_ref=f"SB-{n}", document_date=f"2026-11-1{n}"),
            ),
            201,
        )
    url = f"{LICENCES}/{lic['id']}/links"
    page = ok(await client.get(url, params={"limit": 2}, headers=ws.headers()))
    assert [lk["document_ref"] for lk in page["items"]] == ["SB-0", "SB-1"]
    rest = ok(await client.get(url, params={"cursor": page["next_cursor"]}, headers=ws.headers()))
    assert [lk["document_ref"] for lk in rest["items"]] == ["SB-2"]
    assert rest["next_cursor"] is None
    r = await client.get(f"{LICENCES}/{uuid.uuid4()}/links", headers=ws.headers())
    assert r.status_code == 404


# ---------------------------------------------------------------- AC6 and link validation


async def test_ac6_unit_must_convert_to_the_items_unit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    item = lic["items"][0]
    r = await link(client, ws, lic, **import_line(item, "100", "10.00", unit="LTR"))
    await refused(r, 422, "unit_not_convertible")
    r = await link(client, ws, lic, **import_line(item, "100", "10.00", unit="QQQ"))
    await refused(r, 422, "unit_unknown")
    # Grams convert (the item's unit is KGM).
    lic = ok(await link(client, ws, lic, **import_line(item, "2500", "3.00", unit="GRM")), 201)
    assert lic["items"][0]["used_quantity"] == "2.5000"


async def test_link_validation_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws)
    item = lic["items"][0]
    other = await create(client, ws)
    cases: list[tuple[dict[str, Any], str]] = [
        ({**import_line(item, "1", "1"), "item_id": None}, "link_item_required"),
        (import_line(other["items"][0], "1", "1"), "link_item_unknown"),
        (export_line("1", item_id=item["id"]), "link_item_export"),
        (export_line("1", quantity="5"), "link_quantity_unit"),
        ({**import_line(item, "1", "1"), "quantity": None, "unit": "KGM"}, "link_quantity_unit"),
        (export_line("1.001"), "amount_precision"),
        (export_line("1", customs_declaration_id=str(uuid.uuid4())), "declaration_not_found"),
    ]
    for body, code in cases:
        await refused(await link(client, ws, lic, **body), 422, code)
    lic = ok(await link(client, ws, lic, **export_line("10")), 201)
    r = await link(client, ws, lic, **export_line("10", document_ref="sb-2468101"))
    await refused(r, 409, "licence_link_duplicate")
    # Without or with a stale If-Match.
    r = await client.post(
        f"{LICENCES}/{lic['id']}/links", json=export_line("1"), headers=ws.headers()
    )
    assert r.status_code == 428
    r = await client.post(
        f"{LICENCES}/{lic['id']}/links",
        json=export_line("1", line_no=2),
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 412


async def test_manual_links_are_removed_with_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    lic = ok(await link(client, ws, lic, **export_line("900")), 201)
    link_id = lic["links"][0]["id"]
    url = f"{LICENCES}/{lic['id']}/links/{link_id}"
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 412
    lic = ok(await client.delete(url, headers=if_match(ws.headers(), lic["version"])))
    assert (lic["links"], lic["eo_fulfilled_value"], lic["version"]) == ([], "0.0000", 3)
    r = await client.delete(url, headers=if_match(ws.headers(), lic["version"]))
    assert r.status_code == 404


# ---------------------------------------------------------------- edits and archive


async def test_patch_dates_values_notes_and_items_while_unused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    url = f"{LICENCES}/{lic['id']}"
    r = await client.patch(url, json={"notes": "x"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(
        url,
        json={
            "eo_due_on": "2028-09-30",
            "eo_required_value": "360000.00",
            "notes": "Extension granted",
            "items": [{"description": "Sorbitol 70%", "unit": "KGM", "allowed_value": "15000"}],
        },
        headers=if_match(ws.headers(), 1),
    )
    lic = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert (lic["eo_due_on"], lic["eo_required_value"], lic["notes"]) == (
        "2028-09-30",
        "360000.0000",
        "Extension granted",
    )
    assert [i["allowed_value"] for i in lic["items"]] == ["15000.0000"]
    # Nothing changed: same version.
    same = ok(
        await client.patch(
            url, json={"notes": "Extension granted"}, headers=if_match(ws.headers(), 2)
        )
    )
    assert same["version"] == 2
    await refused(
        await client.patch(
            url, json={"eo_due_on": "2020-01-01"}, headers=if_match(ws.headers(), 2)
        ),
        422,
        "licence_dates",
    )
    await refused(
        await client.patch(url, json={"eo_due_on": None}, headers=if_match(ws.headers(), 2)),
        422,
        "licence_field_required",
    )
    r = await client.patch(url, json={"currency": "EUR"}, headers=if_match(ws.headers(), 2))
    assert r.status_code == 422

    lic = ok(await link(client, ws, lic, **import_line(lic["items"][0], "1", "1")), 201)
    r = await client.patch(
        url,
        json={"items": [{"description": "y", "unit": "KGM", "allowed_value": "1"}]},
        headers=if_match(ws.headers(), lic["version"]),
    )
    await refused(r, 409, "licence_items_in_use")
    # Dates still change with links.
    lic = ok(
        await client.patch(
            url, json={"notes": None}, headers=if_match(ws.headers(), lic["version"])
        )
    )
    assert lic["notes"] is None
    async with tenant_session(ctx(ws), ws.sessions) as s:
        types = [
            e.type
            for e in (
                await s.execute(
                    select(DomainEvent)
                    .where(DomainEvent.subject_id == uuid.UUID(lic["id"]))
                    .order_by(DomainEvent.created_at)
                )
            ).scalars()
        ]
    assert types.count("licence.updated") == 2


async def test_closed_licence_refuses_writes_before_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = await s.get(ReliefAuthorisation, uuid.UUID(lic["id"]))
        assert row is not None
        row.status = "closed"
        row.closing_ref = "EODC/2028/001"
        row.closed_on = date(2028, 6, 1)
    url = f"{LICENCES}/{lic['id']}"
    shown = ok(await client.get(url, headers=ws.headers()))
    assert (shown["status_label"], shown["eodc_ref"], shown["closed_on"]) == (
        "Closed",
        "EODC/2028/001",
        "2028-06-01",
    )
    # A stale ETag still gets the meaningful 409.
    r = await client.patch(url, json={"notes": "x"}, headers=if_match(ws.headers(), 99))
    await refused(r, 409, "licence_closed")
    await refused(
        await link(client, ws, {**lic, "version": 99}, **export_line("1")), 409, "licence_closed"
    )


async def test_archive_only_without_links(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws)
    url = f"{LICENCES}/{lic['id']}"
    lic = ok(await link(client, ws, lic, **export_line("5")), 201)
    await refused(
        await client.delete(url, headers=if_match(ws.headers(), lic["version"])),
        409,
        "licence_in_use",
    )
    lic = ok(
        await client.delete(
            f"{url}/links/{lic['links'][0]['id']}", headers=if_match(ws.headers(), lic["version"])
        )
    )
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 412
    assert (
        await client.delete(url, headers=if_match(ws.headers(), lic["version"]))
    ).status_code == 204
    assert ok(await client.get(LICENCES, headers=ws.headers()))["items"] == []
    r = await client.patch(
        url, json={"notes": "x"}, headers=if_match(ws.headers(), lic["version"] + 1)
    )
    await refused(r, 409, "subject_archived")


# ---------------------------------------------------------------- list


async def test_list_filters_and_paging(client: httpx.AsyncClient, ws: Workspace) -> None:
    early = await create(client, ws, eo_due_on="2027-06-30")
    late = await create(client, ws)
    epcg = await create(client, ws, programme_code="EPCG", eo_due_on="2032-09-30")

    def ids(page: dict[str, Any]) -> list[str]:
        return [i["id"] for i in page["items"]]

    everything = ok(await client.get(LICENCES, headers=ws.headers()))
    assert ids(everything) == [early["id"], late["id"], epcg["id"]]
    page = ok(await client.get(LICENCES, params={"limit": 2}, headers=ws.headers()))
    assert ids(page) == [early["id"], late["id"]]
    rest = ok(
        await client.get(LICENCES, params={"cursor": page["next_cursor"]}, headers=ws.headers())
    )
    assert ids(rest) == [epcg["id"]]
    by_programme = ok(
        await client.get(LICENCES, params={"programme_code": "epcg"}, headers=ws.headers())
    )
    assert ids(by_programme) == [epcg["id"]]
    due = ok(await client.get(LICENCES, params={"due_before": "2028-03-31"}, headers=ws.headers()))
    assert ids(due) == [early["id"], late["id"]]
    assert (
        ok(await client.get(LICENCES, params={"pack_code": "EU"}, headers=ws.headers()))["items"]
        == []
    )
    assert (
        len(
            ok(await client.get(LICENCES, params={"status": "active"}, headers=ws.headers()))[
                "items"
            ]
        )
        == 3
    )
    assert (
        ok(await client.get(LICENCES, params={"status": "closed"}, headers=ws.headers()))["items"]
        == []
    )
    r = await client.get(LICENCES, params={"status": "nope"}, headers=ws.headers())
    assert r.status_code == 422


# ---------------------------------------------------------------- AC5


async def test_ac5_eu_inward_processing_works_the_same_way(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    body = {
        "number": "IPO-DE-2026-0042",
        "programme_code": "INWARD_PROCESSING",
        "issued_on": "2026-06-01",
        "import_valid_until": "2027-05-31",
        "eo_due_on": "2027-11-30",
        "currency": "EUR",
        "duty_saved": "18500.00",
        "eo_required_value": "240000.00",
        "items": [
            {
                "description": "Cocoa beans (synthetic)",
                "hs_code": "18010000",
                "unit": "TNE",
                "allowed_quantity": "40",
                "allowed_value": "160000.00",
            }
        ],
    }
    lic = ok(await client.post(LICENCES, json=body, headers=de.headers()), 201)
    assert (lic["pack_code"], lic["programme_name"]) == ("EU", "Inward processing")
    assert lic["authorisation_label"] == "Inward processing authorisation number"
    assert lic["status"] == "active"
    item = lic["items"][0]
    lic = ok(
        await link(
            client,
            de,
            lic,
            **import_line(item, "12500", "50000.00", unit="KGM", document_ref="26DE1234567890A1"),
        ),
        201,
    )
    assert lic["items"][0]["used_quantity"] == "12.5000"
    lic = ok(await link(client, de, lic, **export_line("90000.00", document_ref="26DE99")), 201)
    assert lic["eo_fulfilled_value"] == "90000.0000"
    assert lic["warnings"] == []
    # An Indian scheme isn't the EU pack's.
    r = await client.post(LICENCES, json=aa_body(), headers=de.headers())
    await refused(r, 422, "programme_not_relief")
    # A Mexican IMMEX programme can be named with its pack.
    immex = ok(
        await client.post(
            LICENCES,
            json={**body, "number": "IMMEX-2026-001", "pack_code": "MX", "programme_code": "IMMEX"},
            headers=de.headers(),
        ),
        201,
    )
    assert immex["pack_code"] == "MX"


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lic = await create(client, ws)
    lic = ok(await link(client, ws, lic, **export_line("10")), 201)
    url = f"{LICENCES}/{lic['id']}"
    other = other_ws.headers()
    assert (await client.get(url, headers=other)).status_code == 404
    assert (await client.get(f"{url}/links", headers=other)).status_code == 404
    r = await client.patch(url, json={"notes": "x"}, headers=if_match(other, lic["version"]))
    assert r.status_code == 404
    assert (await link(client, other_ws, lic, **export_line("1"))).status_code == 404
    r = await client.delete(
        f"{url}/links/{lic['links'][0]['id']}", headers=if_match(other, lic["version"])
    )
    assert r.status_code == 404
    assert (await client.delete(url, headers=if_match(other, lic["version"]))).status_code == 404
    assert ok(await client.get(LICENCES, headers=other))["items"] == []
    # The same number is free in another workspace.
    body = {**aa_body(number=lic["number"]), "pack_code": "IN"}
    theirs = ok(await client.post(LICENCES, json=body, headers=other), 201)
    assert theirs["number"] == lic["number"]
    assert ok(await client.get(url, headers=ws.headers()))["version"] == lic["version"]


async def test_ac7_rls_on_all_three_tables(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lic = await create(client, ws)
    ok(await link(client, ws, lic, **import_line(lic["items"][0], "1", "1")), 201)
    for model in (ReliefAuthorisation, ReliefAuthorisationItem, ReliefAuthorisationLink):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() >= 1
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
    # Writing a row for another workspace is refused by the policy's WITH CHECK.
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            s.add(
                ReliefAuthorisationLink(
                    tenant_id=ws.tenant_id,
                    authorisation_id=uuid.UUID(lic["id"]),
                    kind="export",
                    source="manual",
                    document_ref="SB-X",
                    document_date=date(2026, 11, 1),
                    line_no=1,
                    value=Decimal("1"),
                )
            )


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws)
    lic = ok(await link(client, ws, lic, **import_line(lic["items"][0], "10", "12.00")), 201)
    url = f"{LICENCES}/{lic['id']}"
    for role in (Role.VIEWER, Role.OPERATIONS, Role.SALES):
        headers = await ws.add_member(role)
        # Read-only, without values.
        shown = ok(await client.get(url, headers=headers))
        assert shown["amounts_visible"] is False
        assert (shown["duty_saved"], shown["eo_required_value"], shown["eo_fulfilled_value"]) == (
            None,
            None,
            None,
        )
        assert shown["items"][0]["allowed_value"] is None
        assert shown["items"][0]["used_value"] is None
        assert shown["items"][0]["used_quantity"] == "10.0000"  # quantities stay visible
        assert shown["links"][0]["value"] is None
        listed = ok(await client.get(LICENCES, headers=headers))
        assert listed["items"][0]["duty_saved"] is None
        assert ok(await client.get(f"{url}/links", headers=headers))["items"][0]["value"] is None
        assert (await client.post(LICENCES, json=aa_body(), headers=headers)).status_code == 403
        r = await client.patch(url, json={"notes": "x"}, headers=if_match(headers, lic["version"]))
        assert r.status_code == 403
        assert (await link(client, ws, lic, headers=headers, **export_line("1"))).status_code == 403
        r = await client.delete(url, headers=if_match(headers, lic["version"]))
        assert r.status_code == 403
        r = await client.delete(
            f"{url}/links/{lic['links'][0]['id']}", headers=if_match(headers, lic["version"])
        )
        assert r.status_code == 403

    # Admins read values (finance:read) but don't write (no finance:write).
    admin = await ws.add_member(Role.ADMIN)
    assert ok(await client.get(url, headers=admin))["duty_saved"] == "42000.0000"
    assert (await client.post(LICENCES, json=aa_body(), headers=admin)).status_code == 403

    finance = await ws.add_member(Role.FINANCE)
    theirs = await create(client, ws, headers=finance)
    assert theirs["amounts_visible"] is True
    assert ok(await link(client, ws, theirs, headers=finance, **export_line("1")), 201)
