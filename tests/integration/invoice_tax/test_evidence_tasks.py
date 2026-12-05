"""Proof-of-export evidence tasks end to end (#69): issuing an invoice under a treatment with an
evidence rule opens one task on the invoice, due by the rule; an export-dated rule waits for the
declaration's exit; the task closes itself when the documents are on the shipment; replays add
nothing; tenants never see each other's tasks. The seller pack's treatments are swapped for a
synthetic one (the real pack stays as it is), so no test depends on a pack's current contents.
All data is synthetic."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.packs.base import CountryPack
from app.packs.facts import (
    DayCount,
    Deadline,
    Destination,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)
from app.packs.registry import get_pack
from app.repositories import event_hooks
from app.services.calendars.business_days import calendar_for
from app.services.invoice_tax.evidence import EvidenceTaskService, dedupe_key
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx, finalize, rows
from tests.integration.payments.support import (
    API,
    INVOICES,
    customer,
    invoice,
    ok,
    sales_order,
    shipment,
)
from tests.synthetic_documents import pdf

SOURCE = "https://example.test/synthetic-vat-notice"
TASKS = f"{API}/tasks"
NEEDED = ("EXPORT_DECL", "BL")
CONSEQUENCE = "Charge VAT at the standard rate."
VERIFY = "Confirm the evidence period with the tax authority"
ISSUE = date(2026, 12, 10)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


def evidence_rule(
    start: StartEvent = StartEvent.INVOICE_DATE,
    *,
    months: int | None = 3,
    days: int | None = None,
    day_count: DayCount = DayCount.CALENDAR,
    checked: bool = True,
) -> EvidenceRule:
    return EvidenceRule(
        documents=NEEDED,
        deadline=Deadline(
            start=start,
            months=months,
            days=days,
            day_count=day_count,
            rule="Proof obtained within the period",
        ),
        consequence=CONSEQUENCE,
        provenance=verified(SOURCE) if checked else to_verify(SOURCE, what=VERIFY),
    )


def synthetic(evidence: EvidenceRule | None) -> TaxTreatment:
    return TaxTreatment(
        code="SYN_EXPORT_ZERO",
        name="Synthetic export, zero-rated",
        applies_when="Goods leave the country",
        legal_basis="Synthetic VAT Act s.1",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=evidence,
        provenance=verified(SOURCE),
    )


Use = Callable[[EvidenceRule | None], None]


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch) -> Use:
    """Make the seller's pack state only the synthetic treatment (with this evidence rule)."""

    def _use(evidence: EvidenceRule | None) -> None:
        treatment = synthetic(evidence)

        def pack(code: str | None) -> CountryPack:
            return dataclasses.replace(get_pack(code), tax_treatments=(treatment,))

        monkeypatch.setattr("app.services.invoice_tax.service.get_pack", pack)

    return _use


# ---------------------------------------------------------------- builders


async def issued(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    with_shipment: bool = False,
    draft: bool = False,
    buyer_country: str = "DE",
    **kw: Any,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    cust = await customer(client, ws, country=buyer_country)
    so = await sales_order(client, ws, cust)
    ship = (
        await shipment(client, ws, cust, so["id"], owner_user_id=str(ws.owner_id))
        if with_shipment
        else None
    )
    if ship is not None:
        kw["shipment_id"] = ship["id"]
    return await invoice(client, ws, so["id"], draft=draft, **kw), ship


async def evidence_tasks(
    client: httpx.AsyncClient, ws: Workspace, invoice_id: str
) -> list[dict[str, Any]]:
    r = await client.get(
        TASKS,
        params={"subject_type": "invoice", "subject_id": invoice_id},
        headers=ws.headers(),
    )
    return [t for t in ok(r)["items"] if t["about_type"] == "tax_evidence"]


async def one_task(client: httpx.AsyncClient, ws: Workspace, invoice_id: str) -> dict[str, Any]:
    [task] = await evidence_tasks(client, ws, invoice_id)
    return task


async def task_rows(ws: Workspace, invoice_id: str) -> int:
    found = await rows(
        ws,
        "SELECT id FROM tasks WHERE dedupe_key = :key",
        key=dedupe_key(uuid.UUID(invoice_id)),
    )
    return len(found)


async def upload(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, code: str
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (f"{code}.pdf", pdf([[f"synthetic {code} {uuid.uuid4()}"]]), "application/pdf")
        },
        data={"shipment_id": shipment_id, "document_type_code": code},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def shipping_bill(shipment_id: str, filed_on: date) -> dict[str, Any]:
    """A filed Indian shipping bill (synthetic)."""
    return {
        "shipment_id": shipment_id,
        "type_code": "SHIPPING_BILL",
        "number": f"{uuid.uuid4().int % 10_000_000:07d}",
        "declaration_date": filed_on.isoformat(),
        "customs_office": "INNSA1",
        "currency": "USD",
        "value": "12450.00",
        "exchange_rate": "84.10",
        "data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
        "lines": [
            {
                "description": "Acetone 99.5% min, 160 kg drums",
                "tariff_code": "29141100",
                "quantity": "1000",
                "quantity_unit": "KGM",
                "value": "12450.00",
                "data": {"scheme_code": "19", "rodtep": True, "drawback_serial_no": "291401"},
            }
        ],
    }


async def customs_event(
    client: httpx.AsyncClient, ws: Workspace, declaration_id: str, kind: str, on: date, **kw: str
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/customs-declarations/{declaration_id}/events",
        json={"kind": kind, "date": on.isoformat(), **kw},
        headers=ws.headers(),
    )
    return ok(r, 201)


# ---------------------------------------------------------------- AC1


async def test_ac1_issuing_opens_one_task_due_three_months_on(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    inv, _ = await issued(client, ws, issue_date=ISSUE.isoformat())
    assert inv["tax_treatment_code"] == "SYN_EXPORT_ZERO"
    task = await one_task(client, ws, inv["id"])
    assert task["title"] == f"Collect proof of export for {inv['ref']}"
    assert task["due_at"].startswith("2027-03-10T00:00:00")
    assert task["subject_type"] == "invoice"
    assert task["subject_id"] == inv["id"]
    assert task["about_id"] == inv["id"]
    assert (task["status"], task["priority"]) == ("open", "high")
    assert task["assignee_user_id"] is None  # no shipment, so nobody owns it yet
    detail = task["detail"]
    assert detail.startswith("Needed: ")
    assert "(EXPORT_DECL)" in detail
    assert "Bill of lading (BL)" in detail
    assert f"If missing: {CONSEQUENCE}" in detail
    assert "Deadline to verify" not in detail
    # Written by the system, with an activity line on the task.
    audit = await rows(
        ws,
        "SELECT actor_type, actor_id, summary FROM audit_log WHERE subject_id = :id",
        id=task["id"],
    )
    assert [(a[0], a[1]) for a in audit] == [("system", None)]
    assert inv["ref"] in audit[0][2]


async def test_ac1_finalising_a_draft_opens_the_task_for_the_shipment_owner(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    draft, ship = await issued(client, ws, with_shipment=True, draft=True)
    assert await evidence_tasks(client, ws, draft["id"]) == []  # a draft isn't issued
    inv = await finalize(client, ws, draft, {"issue_date": ISSUE.isoformat()})
    task = await one_task(client, ws, inv["id"])
    assert task["title"] == f"Collect proof of export for {inv['ref']}"
    assert task["due_at"].startswith("2027-03-10")
    assert ship is not None
    assert task["assignee_user_id"] == str(ws.owner_id)


# ---------------------------------------------------------------- AC2


async def test_ac2_working_days_use_the_seller_calendar(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule(months=None, days=10, day_count=DayCount.WORKING))
    friday = date(2026, 12, 11)
    inv, _ = await issued(client, ws, issue_date=friday.isoformat())
    task = await one_task(client, ws, inv["id"])
    expected = calendar_for("IN", friday).add_business_days(friday, 10)
    assert task["due_at"].startswith(expected.isoformat())
    # Two weekends at least lie inside: the working-day count lands later than 10 calendar days.
    assert expected > friday + timedelta(days=10)


# ---------------------------------------------------------------- AC3


async def test_ac3_export_rule_waits_for_the_declaration_exit(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule(StartEvent.EXPORT))
    today = clock.now().date()
    filed = today - timedelta(days=3)
    inv, ship = await issued(client, ws, with_shipment=True, issue_date=filed.isoformat())
    assert ship is not None
    task = await one_task(client, ws, inv["id"])
    assert task["due_at"] is None
    assert "No due date yet: it is set when the export date is recorded" in task["detail"]

    declaration = ok(
        await client.post(
            f"{API}/customs-declarations",
            json=shipping_bill(ship["id"], filed),
            headers=ws.headers(),
        ),
        201,
    )
    await customs_event(client, ws, declaration["id"], "leo", filed + timedelta(days=1))
    still = await one_task(client, ws, inv["id"])
    assert still["due_at"] is None  # cleared, not exited yet
    exited = filed + timedelta(days=2)
    await customs_event(client, ws, declaration["id"], "egm", exited, ref="EGM-5521")

    task = await one_task(client, ws, inv["id"])
    month, year = exited.month + 3, exited.year
    if month > 12:
        month, year = month - 12, year + 1
    assert task["due_at"].startswith(date(year, month, exited.day).isoformat())
    assert "No due date" not in task["detail"]
    assert task["version"] == still["version"] + 1
    summaries = [
        r[0]
        for r in await rows(
            ws, "SELECT summary FROM audit_log WHERE subject_id = :id", id=task["id"]
        )
    ]
    assert any("due date set" in s for s in summaries)


# ---------------------------------------------------------------- AC4


async def test_ac4_the_last_document_closes_the_task(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    inv, ship = await issued(client, ws, with_shipment=True)
    assert ship is not None
    await upload(client, ws, ship["id"], "EXPORT_DECL")
    assert (await one_task(client, ws, inv["id"]))["status"] == "open"
    await upload(client, ws, ship["id"], "BL")

    task = await one_task(client, ws, inv["id"])
    assert task["status"] == "done"
    assert task["completed_at"] is not None
    audit = await rows(
        ws,
        "SELECT actor_type, summary, changes FROM audit_log WHERE subject_id = :id"
        " ORDER BY created_at, id",
        id=task["id"],
    )
    closed = audit[-1]
    assert closed[0] == "system"
    assert closed[1].startswith("Closed automatically")
    assert ship["ref"] in closed[1]
    assert closed[2]["status"] == {"from": "open", "to": "done"}
    events = await rows(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :id AND type = 'task.updated'",
        id=task["id"],
    )
    assert [e[0]["status"] for e in events] == ["done"]
    # Another document later changes nothing.
    await upload(client, ws, ship["id"], "BL")
    again = await one_task(client, ws, inv["id"])
    assert (again["status"], again["version"]) == ("done", task["version"])


async def test_ac4_documents_already_on_the_shipment_close_it_at_issue(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    draft, ship = await issued(client, ws, with_shipment=True, draft=True)
    assert ship is not None
    for code in NEEDED:
        await upload(client, ws, ship["id"], code)
    inv = await finalize(client, ws, draft)
    assert (await one_task(client, ws, inv["id"]))["status"] == "done"


# ---------------------------------------------------------------- AC5


async def test_ac5_issuing_twice_or_replaying_never_adds_a_task(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    draft, _ = await issued(client, ws, draft=True)
    inv = await finalize(client, ws, draft)
    again = await client.post(
        f"{INVOICES}/{inv['id']}/finalize",
        json={},
        headers={**ws.headers(), "If-Match": f'W/"{inv["version"]}"'},
    )
    assert again.status_code == 409
    invoice_id = uuid.UUID(inv["id"])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        service = EvidenceTaskService.on(ctx(ws), s)
        first = await service.on_issued(invoice_id)
        second = await service.on_issued(invoice_id)
        assert first is not None
        assert second is not None
        assert first.id == second.id
        # Replaying the domain event through the hooks.
        [event] = (
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == invoice_id, DomainEvent.type == "invoice.issued"
                    )
                )
            )
            .scalars()
            .all()
        )
        await event_hooks.run(s, ctx(ws), event)
    assert await task_rows(ws, inv["id"]) == 1
    assert len(await evidence_tasks(client, ws, inv["id"])) == 1


# ---------------------------------------------------------------- AC6


async def test_ac6_no_evidence_rule_no_task(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(None)
    inv, _ = await issued(client, ws)
    assert inv["tax_treatment_code"] == "SYN_EXPORT_ZERO"
    assert await evidence_tasks(client, ws, inv["id"]) == []
    assert await task_rows(ws, inv["id"]) == 0


async def test_ac6_a_proforma_opens_no_task(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    inv, _ = await issued(client, ws, kind="proforma")
    assert inv["kind"] == "proforma"
    assert inv["status"] == "open"
    assert await evidence_tasks(client, ws, inv["id"]) == []
    assert await task_rows(ws, inv["id"]) == 0


async def test_ac6_to_verify_rule_carries_the_verify_note(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(evidence_rule(checked=False))
    inv, _ = await issued(client, ws, issue_date=ISSUE.isoformat())
    task = await one_task(client, ws, inv["id"])
    assert f"Deadline to verify: {VERIFY}" in task["detail"]
    assert task["due_at"].startswith("2027-03-10")


# ---------------------------------------------------------------- AC7


async def test_ac7_visible_on_the_invoice_and_calendar_isolated_by_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, use: Use
) -> None:
    use(evidence_rule())
    inv, _ = await issued(client, ws, issue_date=ISSUE.isoformat())
    task = await one_task(client, ws, inv["id"])
    # The acceptance test's spelling of the filter shows it too.
    listed = ok(
        await client.get(
            TASKS,
            params={"record_type": "invoice", "record_id": inv["id"]},
            headers=ws.headers(),
        )
    )
    assert task["id"] in {t["id"] for t in listed["items"]}
    window = {"from": "2027-03-01T00:00:00Z", "to": "2027-03-20T00:00:00Z", "kind": "task_due"}
    items = ok(await client.get(f"{API}/calendar", params=window, headers=ws.headers()))["items"]
    mine = [i for i in items if i["id"] == f"task_due:{task['id']}"]
    assert len(mine) == 1
    assert mine[0]["at"].startswith("2027-03-10")
    assert mine[0]["detail"] == task["title"]

    # Tenant B sees nothing of it.
    assert (
        await client.get(f"{TASKS}/{task['id']}", headers=other_ws.headers())
    ).status_code == 404
    other = await client.get(
        TASKS,
        params={"subject_type": "invoice", "subject_id": inv["id"]},
        headers=other_ws.headers(),
    )
    assert other.status_code == 404
    theirs = ok(await client.get(TASKS, headers=other_ws.headers()))["items"]
    assert task["id"] not in {t["id"] for t in theirs}
    cal = ok(await client.get(f"{API}/calendar", params=window, headers=other_ws.headers()))
    assert all(i["id"] != f"task_due:{task['id']}" for i in cal["items"])
    assert await task_rows(other_ws, inv["id"]) == 0
    # Tenant B's own invoices open their own task, never touching A's.
    # (Tenant B sells from DE: its buyer is abroad, in the US.)
    b_inv, _ = await issued(client, other_ws, buyer_country="US", issue_date=ISSUE.isoformat())
    assert len(await evidence_tasks(client, other_ws, b_inv["id"])) == 1
    assert len(await evidence_tasks(client, ws, inv["id"])) == 1
