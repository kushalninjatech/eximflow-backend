"""Documents that show supplier costs (ADR 0025, ADR 0089 amendment 1): a generated supplier PO, a
document belonging to a purchase order, a file attached to a purchase order. Roles that may not
see costs (viewer) get none of them from lists, files, search or lookup, and 403 `costs_hidden` on
every read (detail, download, page images, fields, data, versions, diff, generated document,
comments); finance and trade roles read them; documents without costs stay visible to all."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, SO, create_quotation, line, master
from tests.integration.sales.support import API, GENERATE, GENERATED, confirmed_order, ok, problem
from tests.synthetic_documents import pdf

DOCS = f"{API}/documents"
FILES = f"{API}/files"


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    queue = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


@pytest.fixture
async def docs(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """A generated supplier PO, a supplier invoice uploaded to the PO, a file attached to the PO,
    and a quotation document (no costs)."""
    m = await master(client, ws)
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    po = split["purchase_orders"][0]
    supplier_po = await ok(
        await client.post(
            GENERATE,
            json={"type": "SUPPLIER_PO", "purchase_order_id": po["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    invoice = await ok(
        await client.post(
            DOCS,
            files={
                "file": (
                    "supplier-invoice.pdf",
                    pdf([["INVOICE", "synthetic 1"]]),
                    "application/pdf",
                )
            },
            data={"document_type_code": "CI", "purchase_order_id": po["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    attached = await ok(
        await client.post(
            FILES,
            files={
                "file": ("supplier-quote.pdf", pdf([["QUOTE", "synthetic 2"]]), "application/pdf")
            },
            data={"subject_type": "purchase_order", "subject_id": po["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    q = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    offer = await ok(
        await client.post(
            GENERATE, json={"type": "QUOTATION", "quotation_id": q["id"]}, headers=ws.headers()
        ),
        201,
    )
    return {
        "po": po,
        "quotation": q,
        "supplier_po": supplier_po,
        "hidden": [supplier_po["document_id"], invoice["id"], attached["document_id"]],
        "visible": offer["document_id"],
    }


async def _ids(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> set[str]:
    page = await ok(await client.get(DOCS, params=params, headers=headers))
    return {d["id"] for d in page["items"]}


async def test_viewers_get_no_cost_document_from_any_read(
    client: httpx.AsyncClient, ws: Workspace, docs: dict[str, Any]
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    listed = await _ids(client, viewer)
    assert docs["visible"] in listed
    assert not listed & set(docs["hidden"])
    assert await _ids(client, viewer, purchase_order_id=docs["po"]["id"]) == set()
    files = await ok(
        await client.get(
            FILES,
            params={"subject_type": "purchase_order", "subject_id": docs["po"]["id"]},
            headers=viewer,
        )
    )
    assert files["items"] == []
    for doc_id in docs["hidden"]:
        for path in (
            f"{DOCS}/{doc_id}",
            f"{DOCS}/{doc_id}/download",
            f"{DOCS}/{doc_id}/pages/1.png",
            f"{DOCS}/{doc_id}/fields",
            f"{DOCS}/{doc_id}/versions",
            f"{DOCS}/{doc_id}/diff",
        ):
            problem(await client.get(path, headers=viewer), 403, "costs_hidden")
        comments = await client.get(
            f"{API}/comments",
            params={"subject_type": "document", "subject_id": doc_id},
            headers=viewer,
        )
        problem(comments, 403, "costs_hidden")
    problem(
        await client.get(f"{DOCS}/{docs['hidden'][0]}/data", headers=viewer), 403, "costs_hidden"
    )
    problem(await client.get(f"{GENERATED}/{docs['supplier_po']['id']}", headers=viewer), 403)
    # Search and lookup: the purchase order itself (amounts hidden), never its documents.
    ref = docs["po"]["ref"]
    hidden = set(docs["hidden"])
    found = await ok(await client.get(f"{API}/search", params={"q": ref}, headers=viewer))
    assert not {h["subject_id"] for h in found["items"]} & hidden
    looked = await client.get(f"{API}/lookup", params={"ref": ref}, headers=viewer)
    if looked.status_code == 200:
        assert not {h["subject_id"] for h in looked.json()["matches"]} & hidden
    owner = await ok(await client.get(f"{API}/lookup", params={"ref": ref}, headers=ws.headers()))
    assert docs["supplier_po"]["document_id"] in {h["subject_id"] for h in owner["matches"]}
    # Documents without costs stay readable.
    await ok(await client.get(f"{DOCS}/{docs['visible']}", headers=viewer))
    await ok(await client.get(f"{DOCS}/{docs['visible']}/download", headers=viewer))


@pytest.mark.parametrize("role", [Role.FINANCE, Role.SALES, Role.PURCHASING])
async def test_cost_roles_read_them(
    client: httpx.AsyncClient, ws: Workspace, docs: dict[str, Any], role: Role
) -> None:
    member = await ws.add_member(role)
    listed = await _ids(client, member, purchase_order_id=docs["po"]["id"])
    assert set(docs["hidden"][:2]) <= listed
    for doc_id in docs["hidden"]:
        await ok(await client.get(f"{DOCS}/{doc_id}", headers=member))
        await ok(await client.get(f"{DOCS}/{doc_id}/download", headers=member))
        await ok(await client.get(f"{DOCS}/{doc_id}/versions", headers=member))
    files = await ok(
        await client.get(
            FILES,
            params={"subject_type": "purchase_order", "subject_id": docs["po"]["id"]},
            headers=member,
        )
    )
    assert {f["document_id"] for f in files["items"]} == set(docs["hidden"])
    found = await ok(
        await client.get(
            f"{API}/search", params={"q": docs["po"]["ref"], "types": "document"}, headers=member
        )
    )
    assert docs["hidden"][0] in {h["subject_id"] for h in found["items"]}


async def test_quotation_files_list_its_generated_document(
    client: httpx.AsyncClient, ws: Workspace, docs: dict[str, Any]
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    files = await ok(
        await client.get(
            FILES,
            params={"subject_type": "quotation", "subject_id": docs["quotation"]["id"]},
            headers=viewer,
        )
    )
    assert [f["document_id"] for f in files["items"]] == [docs["visible"]]
    assert (await ok(await client.get(f"{QT}/{docs['quotation']['id']}", headers=viewer)))[
        "document"
    ]["document_id"] == docs["visible"]
