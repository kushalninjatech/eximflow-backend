"""The duty-relief ledger hook (ADR 0376 §6, ADR 0126 §9): a relief claim naming an
authorisation's number keeps one `source=claim` link on it, written in the claim's own
transaction; changes to the claim move the link; claims recorded before the authorisation are
picked up when it is created; claim links can't be deleted directly. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.relief import ReliefAuthorisationLink
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.payments import PaymentLookups, PaymentRepositories
from app.repositories.relief import ReliefRepository
from app.schemas.payments import IncentiveUpdate
from app.services.incentive_service import IncentiveService
from app.services.relief_ledger import AuthorisationLedger, ReliefEntry
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    INCENTIVES,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    post,
    sales_order,
    shipment,
)
from tests.integration.payments.test_licences_api import LICENCES, aa_body, create, refused

AA = "ADVANCE_AUTHORISATION"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _shipment(
    client: httpx.AsyncClient, ws: Workspace, *, direction: str = "export", dest: str = "DE"
) -> str:
    cust = await customer(client, ws)
    made = await shipment(
        client, ws, cust, None, trade_direction=direction, destination_country=dest
    )
    return str(made["id"])


async def _claim(
    client: httpx.AsyncClient,
    ws: Workspace,
    number: str | None,
    *,
    programme: str = AA,
    ship: str | None = None,
    declaration: str | None = "SB-1357911",
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "shipment_id": ship or await _shipment(client, ws),
        "programme_code": programme,
        **kw,
    }
    if declaration is not None:
        body |= {"declaration_ref": declaration, "declaration_date": "2026-11-20"}
    if number is not None:
        body["declaration_data"] = {"authorisation_ref": number}
    return await post(client, INCENTIVES, body, ws.headers())


async def _patch_claim(
    client: httpx.AsyncClient, ws: Workspace, claim: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.patch(
        f"{INCENTIVES}/{claim['id']}", json=body, headers=if_match(ws.headers(), claim["version"])
    )
    return ok(r)


async def _licence(client: httpx.AsyncClient, ws: Workspace, lic: dict[str, Any]) -> dict[str, Any]:
    return ok(await client.get(f"{LICENCES}/{lic['id']}", headers=ws.headers()))


class RollbackError(Exception):
    pass


async def _link_then_fail(ws: Workspace, claim: dict[str, Any], number: str) -> None:
    """Name the authorisation on the claim through the incentive service with the real ledger,
    see the link inside the transaction, then fail so the transaction rolls back."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        service = IncentiveService(
            ctx(ws),
            PaymentRepositories.on(s),
            PaymentLookups.on(s),
            None,
            amounts_visible=True,
            relief_ledger=AuthorisationLedger(
                ctx(ws), ReliefRepository(s), AuditRepository(s), EventRepository(s)
            ),
        )
        await service.update(
            uuid.UUID(claim["id"]),
            IncentiveUpdate(declaration_data={"authorisation_ref": number}),
            expected_version=claim["version"],
        )
        assert await ReliefRepository(s).claim_link(uuid.UUID(claim["id"])) is not None
        raise RollbackError


# ---------------------------------------------------------------- AC4


async def test_ac4_a_relief_claim_creates_a_claim_link(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, number="0310000101")
    claim = await _claim(client, ws, "0310000101")
    lic = await _licence(client, ws, lic)
    (lk,) = lic["links"]
    assert (lk["source"], lk["kind"], lk["claim_id"]) == ("claim", "export", claim["id"])
    assert (lk["document_ref"], lk["document_date"], lk["line_no"]) == (
        "SB-1357911",
        "2026-11-20",
        0,
    )
    assert lk["item_id"] is None
    # No invoice or customs declaration in USD to value it: zero, and flagged.
    assert lk["value"] == "0.0000"
    assert lic["warnings"] == ["claim_value_missing"]
    assert lic["version"] == 2
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(
                select(DomainEvent)
                .where(DomainEvent.subject_id == uuid.UUID(lic["id"]))
                .order_by(DomainEvent.created_at)
            )
        ).scalars()
        types = [(e.type, e.payload.get("claim_id")) for e in events]
    assert types == [("licence.created", None), ("licence.link_added", claim["id"])]


async def test_ac4_claim_link_is_valued_from_its_invoice_in_the_licence_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, number="0310000102")
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    claim = await _claim(client, ws, "0310000102", ship=str(ship["id"]))
    assert claim["invoice_id"] == inv["id"]
    lic = await _licence(client, ws, lic)
    (lk,) = lic["links"]
    assert lk["value"] == inv["total_amount"] == "12450.0000"
    assert lic["eo_fulfilled_value"] == "12450.0000"
    assert lic["warnings"] == []


async def test_ac4_changing_the_claim_updates_or_moves_the_link(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await create(client, ws, number="0310000103")
    second = await create(client, ws, number="0310000104")
    claim = await _claim(client, ws, "0310000103")

    claim = await _patch_claim(
        client, ws, claim, {"declaration_ref": "SB-2000001", "declaration_date": "2026-11-25"}
    )
    first = await _licence(client, ws, first)
    (lk,) = first["links"]
    assert (lk["document_ref"], lk["document_date"]) == ("SB-2000001", "2026-11-25")
    assert first["version"] == 3

    # Naming another authorisation moves the link.
    claim = await _patch_claim(
        client, ws, claim, {"declaration_data": {"authorisation_ref": "0310000104"}}
    )
    first, second = await _licence(client, ws, first), await _licence(client, ws, second)
    assert first["links"] == []
    assert [lk["claim_id"] for lk in second["links"]] == [claim["id"]]

    # A rejected claim neither debits nor discharges.
    claim = await _patch_claim(client, ws, claim, {"status": "rejected"})
    assert (await _licence(client, ws, second))["links"] == []
    # Later edits to a rejected claim leave the ledgers alone.
    claim = await _patch_claim(client, ws, claim, {"notes": "Re-filed"})
    assert (await _licence(client, ws, second))["links"] == []

    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (await s.execute(select(ReliefAuthorisationLink))).scalars().all()
    assert rows == []


async def test_ac4_a_claim_recorded_before_the_authorisation_is_linked_on_create(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    early = await _claim(client, ws, " 0310000105 ")
    undeclared = await _claim(client, ws, "0310000105", declaration=None)
    unrelated = await _claim(client, ws, "0310000999")
    lic = await create(client, ws, number="0310000105")
    assert [lk["claim_id"] for lk in lic["links"]] == [early["id"]]
    assert lic["version"] == 2
    async with tenant_session(ctx(ws), ws.sessions) as s:
        created = (
            await s.execute(
                select(DomainEvent).where(
                    DomainEvent.subject_id == uuid.UUID(lic["id"]),
                    DomainEvent.type == "licence.created",
                )
            )
        ).scalar_one()
    assert created.payload["claims_linked"] == 1
    # The undeclared claim joins once its shipping bill is recorded.
    await _patch_claim(
        client,
        ws,
        undeclared,
        {"declaration_ref": "SB-3000001", "declaration_date": "2026-11-26"},
    )
    lic = await _licence(client, ws, lic)
    assert {lk["claim_id"] for lk in lic["links"]} == {early["id"], undeclared["id"]}
    assert unrelated["id"] not in {lk["claim_id"] for lk in lic["links"]}


async def test_ac4_the_link_is_written_in_the_claims_transaction(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, number="0310000106")
    claim = await _claim(client, ws, None)

    with pytest.raises(RollbackError):
        await _link_then_fail(ws, claim, "0310000106")
    # Rolled back together: the claim kept its facts and the ledger has no link.
    lic = await _licence(client, ws, lic)
    assert lic["links"] == []
    shown = ok(await client.get(f"{INCENTIVES}/{claim['id']}", headers=ws.headers()))
    assert "authorisation_ref" not in shown["declaration_data"]


async def test_hook_ignores_non_relief_and_unknown_entries(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        ledger = AuthorisationLedger(
            ctx(ws), ReliefRepository(s), AuditRepository(s), EventRepository(s)
        )
        for pack, programme in (("IN", "RODTEP"), ("IN", "NOPE"), ("IN", AA)):
            await ledger.entry_changed(
                ReliefEntry(
                    claim_id=uuid.uuid4(),
                    pack_code=pack,
                    programme_code=programme,
                    claim_type=None,
                    shipment_id=uuid.uuid4(),
                    authorisation_ref="X",
                    declaration_ref="SB-1",
                    declaration_date=None,
                    status="eligible",
                    deadline=None,
                )
            )
        assert (await s.execute(select(ReliefAuthorisationLink))).scalars().all() == []


# ---------------------------------------------------------------- AC6


async def test_ac6_claim_links_cannot_be_deleted_directly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, number="0310000107")
    await _claim(client, ws, "0310000107")
    lic = await _licence(client, ws, lic)
    url = f"{LICENCES}/{lic['id']}/links/{lic['links'][0]['id']}"
    await refused(
        await client.delete(url, headers=if_match(ws.headers(), lic["version"])),
        409,
        "link_from_claim",
    )
    # Even with a stale ETag the answer is the meaningful 409.
    await refused(
        await client.delete(url, headers=if_match(ws.headers(), 1)), 409, "link_from_claim"
    )
    # And the licence can't be archived while the claim discharges it.
    await refused(
        await client.delete(
            f"{LICENCES}/{lic['id']}", headers=if_match(ws.headers(), lic["version"])
        ),
        409,
        "licence_in_use",
    )


# ---------------------------------------------------------------- AC5 through the hook


async def test_ac5_eu_inward_processing_claims_debit_the_authorisation(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    body = {
        **aa_body(number="IPO-DE-2026-0042", currency="EUR"),
        "programme_code": "INWARD_PROCESSING",
    }
    lic = ok(await client.post(LICENCES, json=body, headers=de.headers()), 201)
    ship = await _shipment(client, de, direction="import", dest="DE")
    claim = await _claim(
        client,
        de,
        "IPO-DE-2026-0042",
        programme="INWARD_PROCESSING",
        ship=ship,
        declaration="26DE123456789012A1",
    )
    assert claim["pack_code"] == "EU"
    lic = await _licence(client, de, lic)
    (lk,) = lic["links"]
    # Inward processing is an import-side relief: its claims debit the entitlement.
    assert (lk["kind"], lk["source"], lk["claim_id"]) == ("import", "claim", claim["id"])
    assert lk["item_id"] is None
    assert lic["warnings"] == ["claim_value_missing", "link_item_missing"]
    assert lic["eo_fulfilled_value"] == "0.0000"
