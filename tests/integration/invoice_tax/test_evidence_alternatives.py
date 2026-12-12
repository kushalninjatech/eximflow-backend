"""Evidence rules with alternatives end to end (#511): "the customs declaration and one of these
transport documents". Through the real hooks (`invoice.issued`, a document added to the
shipment), the proof-of-export task stays open while only the documents needed in every case are
on file, and closes when the last document of one alternative arrives. The seller pack's
treatments are swapped for a synthetic one (the real pack stays as it is). All data is
synthetic."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.packs.base import CountryPack
from app.packs.facts import (
    Deadline,
    Destination,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    verified,
)
from app.packs.registry import get_pack
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import finalize, rows
from tests.integration.payments.support import API, customer, invoice, ok, sales_order, shipment
from tests.synthetic_documents import pdf

SOURCE = "https://example.test/synthetic-vat-notice"
TASKS = f"{API}/tasks"
CONSEQUENCE = "Charge VAT at the standard rate."


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


def alternatives_rule(
    documents: tuple[str, ...] = ("EXPORT_DECL",),
    any_of: tuple[tuple[str, ...], ...] = (("BL",), ("AWB",)),
) -> EvidenceRule:
    return EvidenceRule(
        documents=documents,
        any_of=any_of,
        deadline=Deadline(
            start=StartEvent.INVOICE_DATE, months=3, rule="Proof obtained within the period"
        ),
        consequence=CONSEQUENCE,
        provenance=verified(SOURCE),
    )


Use = Callable[[EvidenceRule], None]


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch) -> Use:
    """Make the seller's pack state only a synthetic treatment with this evidence rule."""

    def _use(evidence: EvidenceRule) -> None:
        treatment = TaxTreatment(
            code="SYN_EXPORT_ZERO",
            name="Synthetic export, zero-rated",
            applies_when="Goods leave the country",
            legal_basis="Synthetic VAT Act s.1",
            destinations=(Destination.ABROAD,),
            effect=TaxEffect.ZERO_RATED,
            evidence=evidence,
            provenance=verified(SOURCE),
        )

        def pack(code: str | None) -> CountryPack:
            return dataclasses.replace(get_pack(code), tax_treatments=(treatment,))

        monkeypatch.setattr("app.services.invoice_tax.service.get_pack", pack)

    return _use


async def issued(
    client: httpx.AsyncClient, ws: Workspace, *, draft: bool = False
) -> tuple[dict[str, Any], dict[str, Any]]:
    cust = await customer(client, ws, country="DE")
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"], owner_user_id=str(ws.owner_id))
    inv = await invoice(client, ws, so["id"], draft=draft, shipment_id=ship["id"])
    return inv, ship


async def one_task(client: httpx.AsyncClient, ws: Workspace, invoice_id: str) -> dict[str, Any]:
    r = await client.get(
        TASKS,
        params={"subject_type": "invoice", "subject_id": invoice_id},
        headers=ws.headers(),
    )
    [task] = [t for t in ok(r)["items"] if t["about_type"] == "tax_evidence"]
    return dict(task)


async def upload(client: httpx.AsyncClient, ws: Workspace, shipment_id: str, code: str) -> None:
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (f"{code}.pdf", pdf([[f"synthetic {code} {uuid.uuid4()}"]]), "application/pdf")
        },
        data={"shipment_id": shipment_id, "document_type_code": code},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text


async def test_ac3_task_closes_on_one_alternative(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(alternatives_rule())
    inv, ship = await issued(client, ws)
    task = await one_task(client, ws, inv["id"])
    assert task["status"] == "open"
    assert "And one of: " in task["detail"]
    assert "(BL); or " in task["detail"]
    assert "(AWB)." in task["detail"]

    # Only the document needed in every case: no alternative is complete, the task stays open.
    await upload(client, ws, ship["id"], "EXPORT_DECL")
    assert (await one_task(client, ws, inv["id"]))["status"] == "open"

    # The air waybill completes the second alternative: the task closes (no bill of lading).
    await upload(client, ws, ship["id"], "AWB")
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


async def test_ac3_alternative_without_the_common_document_stays_open(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(alternatives_rule())
    inv, ship = await issued(client, ws)
    # Both alternatives held, but not the document needed in every case.
    await upload(client, ws, ship["id"], "BL")
    await upload(client, ws, ship["id"], "AWB")
    assert (await one_task(client, ws, inv["id"]))["status"] == "open"
    await upload(client, ws, ship["id"], "EXPORT_DECL")
    assert (await one_task(client, ws, inv["id"]))["status"] == "done"


async def test_ac3_alternatives_only_close_at_issue_when_already_held(
    client: httpx.AsyncClient, ws: Workspace, use: Use
) -> None:
    use(alternatives_rule((), (("EXPORT_DECL", "BL"), ("EXPORT_DECL", "AWB"))))
    draft, ship = await issued(client, ws, draft=True)
    await upload(client, ws, ship["id"], "EXPORT_DECL")
    await upload(client, ws, ship["id"], "AWB")
    inv = await finalize(client, ws, draft)
    task = await one_task(client, ws, inv["id"])
    assert task["status"] == "done"
    assert task["detail"].startswith("Needed, one of: ")
