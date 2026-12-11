"""#883 bank advice chase on the real database (ADR 0456 "Bank advice chase (#883)"): the
Collections desk's snapshot reads the payments realised against an export invoice with no inward
remittance mapped and the bank party of the account each landed in; a mapped remittance (on the
invoice or its shipping bill) stops the chase, a reversed one restarts it, a recorded stage stops
it; the query count is flat; the item is on Next steps with AI off; remittances wake the case;
another workspace sees nothing. All data is synthetic. Today is 2026-12-01 (frozen)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.desks.base import CaseRef
from app.ai.desks.candidates import ProposeApproval
from app.ai.desks.collections import CollectionsDesk
from app.ai.desks.collections.snapshot import linked_records, read_snapshot
from app.ai.desks.registry import desks
from app.ai.desks.snapshot import Snapshot
from app.core import clock
from app.core.approval_constants import ActionType
from app.core.desk_constants import DeskKey, Provenance
from app.core.tenancy import TenantContext
from app.db.session import DbSession, tenant_session
from app.repositories.desk import DeskRepositories
from app.services.desk_events import install
from tests.integration.access.test_bank_accounts import BANK, company_account
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.desks.support import system
from tests.integration.payments.money_support import IRMS, allocate, irm, rows
from tests.integration.payments.support import API, INVOICES, NOW, if_match, ok, party, payment
from tests.integration.payments.test_export_proceeds_api import _bill, _map_irm
from tests.integration.test_query_counts import counting

DOCUMENT = "Inward remittance message (IRM)"
PAID_ON = "2026-11-15"  # 16 days before today: round (16 - 7) // 7 = 1


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def collections() -> Iterator[CollectionsDesk]:
    """The collections desk is this deployment's desk; the event hook follows its events."""
    desk = CollectionsDesk()
    with desks.override(desk):
        install(desks)
        yield desk
    install(desks)


class _Scope:
    def __init__(self, ctx: TenantContext, session: DbSession) -> None:
        self._ctx = ctx
        self._repos = DeskRepositories.on(session)

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    def repo[R](self, factory: Callable[[DbSession], R]) -> R:
        return self._repos.repo(factory)


def _case(ws: Workspace, invoice_id: str) -> CaseRef:
    return CaseRef(
        id=uuid.uuid4(),
        tenant_id=ws.tenant_id,
        desk=DeskKey.COLLECTIONS,
        subject_type="invoice",
        subject_id=uuid.UUID(invoice_id),
    )


async def _snapshot(ws: Workspace, invoice_id: str) -> Snapshot:
    async with tenant_session(system(ws), ws.sessions) as s:
        return await read_snapshot(_Scope(system(ws), s), _case(ws, invoice_id), now=clock.now())


async def _account(
    client: httpx.AsyncClient, ws: Workspace, *, bank: str | None, label: str = "HDFC EEFC USD"
) -> dict[str, Any]:
    body = company_account(label=label, bank_party_id=bank, is_default=True)
    return ok(await client.post(BANK, json=body, headers=ws.headers()), 201)


async def _bank(client: httpx.AsyncClient, ws: Workspace) -> str:
    """A bank party with a primary email contact."""
    return await party(client, ws, "Synthetic Bank, Fort branch", ["bank"], country="IN")


async def _received(
    client: httpx.AsyncClient,
    ws: Workspace,
    invoice_id: str,
    amount: str,
    account: str,
    *,
    on: str = PAID_ON,
) -> dict[str, Any]:
    p = await payment(
        client, ws, amount, bank_account_id=account, bank_reference=f"FT-{uuid.uuid4().hex[:8]}"
    )
    await allocate(client, ws, p["id"], invoice_id, amount)
    # Synthetic back-dating: the record was realised on `on`.
    await rows(
        ws,
        "UPDATE realisation_records SET realised_on = :d WHERE payment_id = :p RETURNING id",
        d=date.fromisoformat(on),
        p=p["id"],
    )
    return p


async def _setup(
    client: httpx.AsyncClient, ws: Workspace, *, with_bank: bool = True
) -> dict[str, Any]:
    """An IN exporter: a filed shipping bill, an export invoice of USD 1,000.00 paid in full on
    2026-11-15 into "HDFC EEFC USD" (linked to a bank party with a contact)."""
    bank = await _bank(client, ws) if with_bank else None
    account = await _account(client, ws, bank=bank)
    made = await _bill(client, ws, amount="1000.00")
    made["bank"] = bank
    made["account"] = account
    made["payment"] = await _received(client, ws, made["invoice"]["id"], "1000.00", account["id"])
    return made


def _chase(snapshot: Snapshot) -> list[str]:
    return [
        str(snapshot.value(f"bank_advice.{n}.payment_id"))
        for n in range(int(str(snapshot.value("bank_advice.count") or 0)))
    ]


# ---------------------------------------------------------------- AC4: snapshot


async def test_snapshot_reads_the_bank_party(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    made = await _setup(client, ws)
    snapshot = await _snapshot(ws, made["invoice"]["id"])
    assert snapshot.value("bank_advice.rule") is True
    assert snapshot.value("bank_advice.document") == DOCUMENT
    assert snapshot.value("bank_advice.count") == 1
    assert snapshot.value("bank_advice.0.payment_id") == made["payment"]["id"]
    assert snapshot.value("bank_advice.0.realised_on") == date(2026, 11, 15)
    assert snapshot.value("bank_advice.0.amount") == Decimal("1000.0000")
    assert snapshot.value("bank_advice.0.currency") == "USD"
    assert snapshot.value("bank_advice.0.account") == "HDFC EEFC USD"
    assert snapshot.value("party.ad_bank_0.id") == made["bank"]
    assert str(snapshot.value("party.ad_bank_0.name")).startswith("Synthetic Bank, Fort branch")
    assert snapshot.value("party.ad_bank_0.contact") is not None
    assert snapshot.value("party.ad_bank_0.channel") == "email"
    # Provenance: records from people, the bank from master data, the rule computed.
    assert snapshot.facts["bank_advice.0.amount"].provenance is Provenance.PERSON
    assert snapshot.facts["party.ad_bank_0.id"].provenance is Provenance.MASTER_DATA
    assert snapshot.facts["bank_advice.rule"].provenance is Provenance.DETERMINISTIC

    # The plan: the round-1 item and a message to the bank through Approvals.
    items = collections.open_items(snapshot, now=clock.now())
    [item] = [i for i in items if i.key.startswith("bank_advice_missing")]
    assert item.key == f"bank_advice_missing:{made['payment']['id']}:1"
    assert item.waiting_on == "bank"
    assert item.title.startswith(f"{DOCUMENT} not received yet for USD 1,000.00 paid on 2026-11-15")
    candidates = collections.candidates(snapshot, items, now=clock.now())
    [c] = [c for c in candidates if c.item_key == item.key]
    assert isinstance(c, ProposeApproval)
    assert c.proposal.action_type is ActionType.SEND_MESSAGE
    assert str(c.proposal.recipient_party_id) == made["bank"]
    assert c.proposal.money is not None
    assert c.proposal.money.amount == Decimal("1000.0000")


async def test_mapped_remittance_stops_the_chase(client: httpx.AsyncClient, ws: Workspace) -> None:
    by_invoice = await _setup(client, ws)
    await _map_irm(client, ws, "1000.00", {"invoice_id": by_invoice["invoice"]["id"]})
    assert _chase(await _snapshot(ws, by_invoice["invoice"]["id"])) == []

    by_bill = await _setup(client, ws)
    [declaration] = await rows(
        ws,
        "SELECT customs_declaration_id FROM realisation_records WHERE invoice_id = :id",
        id=by_bill["invoice"]["id"],
    )
    assert str(declaration[0]) == by_bill["sb"]["id"]
    assert _chase(await _snapshot(ws, by_bill["invoice"]["id"])) == [by_bill["payment"]["id"]]
    await _map_irm(client, ws, "1000.00", {"declaration_ref": by_bill["sb"]["number"]})
    assert _chase(await _snapshot(ws, by_bill["invoice"]["id"])) == []


async def test_reversed_mapping_restarts_it(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _setup(client, ws)
    mapped = await _map_irm(client, ws, "1000.00", {"invoice_id": made["invoice"]["id"]})
    assert _chase(await _snapshot(ws, made["invoice"]["id"])) == []
    [allocation] = mapped["allocations"]
    r = await client.delete(
        f"{IRMS}/{mapped['id']}/allocations/{allocation['id']}",
        params={"reason": "Mapped to the wrong invoice"},
        headers=if_match(ws.headers(), mapped["version"]),
    )
    ok(r)
    assert _chase(await _snapshot(ws, made["invoice"]["id"])) == [made["payment"]["id"]]


async def test_recorded_stage_stops_the_chase(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _setup(client, ws)
    await rows(
        ws,
        "UPDATE realisation_records SET current_stage = 'bank_advice' WHERE invoice_id = :id"
        " RETURNING id",
        id=made["invoice"]["id"],
    )
    snapshot = await _snapshot(ws, made["invoice"]["id"])
    assert snapshot.value("bank_advice.count") == 0
    assert "party.ad_bank_0.id" not in snapshot.facts


async def test_query_count_is_flat(
    client: httpx.AsyncClient,
    ws: Workspace,
    api_engine: AsyncEngine,
    collections: CollectionsDesk,
) -> None:
    async def count(invoice_id: str) -> int:
        with counting(api_engine) as statements:
            r = await client.get(
                f"{INVOICES}/{invoice_id}/next-steps",
                params={"desk": "collections"},
                headers=ws.headers(),
            )
        keys = [i["key"] for i in ok(r)["items"] if i["key"].startswith("bank_advice_missing")]
        assert keys, r.text
        return len(statements)

    bank = await _bank(client, ws)
    account = await _account(client, ws, bank=bank)
    one = await _bill(client, ws, amount="1000.00")
    await _received(client, ws, one["invoice"]["id"], "1000.00", account["id"])
    four = await _bill(client, ws, amount="1000.00")
    for on in ("2026-11-10", "2026-11-12", "2026-11-15", "2026-11-20"):
        await _received(client, ws, four["invoice"]["id"], "250.00", account["id"], on=on)
    assert len(_chase(await _snapshot(ws, four["invoice"]["id"]))) == 4
    few = await count(one["invoice"]["id"])
    many = await count(four["invoice"]["id"])
    assert many == few


# ---------------------------------------------------------------- AC5: Next steps, AI off


async def test_next_steps_show_the_item_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    ok(
        await client.put(
            f"{API}/ai/features/collections_desk", json={"enabled": False}, headers=ws.headers()
        )
    )
    made = await _setup(client, ws)
    r = await client.get(
        f"{INVOICES}/{made['invoice']['id']}/next-steps",
        params={"desk": "collections"},
        headers=ws.headers(),
    )
    steps = ok(r)
    assert steps["ai_planning"] is False
    [item] = [i for i in steps["items"] if i["key"].startswith("bank_advice_missing")]
    assert item["key"] == f"bank_advice_missing:{made['payment']['id']}:1"
    assert item["title"].startswith(f"{DOCUMENT} not received yet for USD 1,000.00")


# ---------------------------------------------------------------- AC6: waking


async def test_linked_records_include_remittances(client: httpx.AsyncClient, ws: Workspace) -> None:
    desk = CollectionsDesk()
    assert {"remittance.allocated", "remittance.allocation_reversed"} <= desk.wakes_on
    assert "payment.allocated" in desk.wakes_on  # the existing events stay
    made = await _setup(client, ws)
    mapped = await _map_irm(client, ws, "400.00", {"invoice_id": made["invoice"]["id"]})
    on_payment = await irm(client, ws, "600.00", payment_id=made["payment"]["id"])
    unrelated = await irm(client, ws, "600.00")
    async with tenant_session(system(ws), ws.sessions) as s:
        links = await linked_records(
            _Scope(system(ws), s), _case(ws, made["invoice"]["id"]), clock.now()
        )
    remittances = {str(i) for kind, i in links if kind == "inward_remittance"}
    assert mapped["id"] in remittances
    assert on_payment["id"] in remittances
    assert unrelated["id"] not in remittances


# ---------------------------------------------------------------- AC7: isolation


async def test_other_tenant_isolated(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    made = await _setup(client, ws)
    other = await make_workspace()
    theirs = await _setup(client, other, with_bank=False)
    # Tenant B's snapshot of its own invoice: its payment, no bank party (A's is invisible).
    snapshot = await _snapshot(other, theirs["invoice"]["id"])
    assert _chase(snapshot) == [theirs["payment"]["id"]]
    assert snapshot.value("bank_advice.0.account") == "HDFC EEFC USD"
    assert not [k for k in snapshot.facts if k.startswith("party.ad_bank_")]
    # Tenant A's invoice read on B's transaction: nothing.
    async with tenant_session(system(other), other.sessions) as s:
        empty = await read_snapshot(
            _Scope(system(other), s), _case(other, made["invoice"]["id"]), now=clock.now()
        )
    assert empty.facts == {}
    # B cannot point its account at A's bank.
    r = await client.patch(
        f"{BANK}/{theirs['account']['id']}",
        json={"bank_party_id": made["bank"]},
        headers=if_match(other.headers(), theirs["account"]["version"]),
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "bank_party_not_found"


async def test_inactive_bank_party_asks_a_person(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    made = await _setup(client, ws)
    await rows(
        ws, "UPDATE parties SET is_active = false WHERE id = :id RETURNING id", id=made["bank"]
    )
    snapshot = await _snapshot(ws, made["invoice"]["id"])
    assert _chase(snapshot) == [made["payment"]["id"]]
    assert not [k for k in snapshot.facts if k.startswith("party.ad_bank_")]
    items = collections.open_items(snapshot, now=clock.now())
    candidates = collections.candidates(snapshot, items, now=clock.now())
    [c] = [c for c in candidates if c.item_key.startswith("bank_advice_missing")]
    assert c.kind == "ask_person"
