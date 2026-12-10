"""Template candidates API (#692, IMX-05): the documented order and shape, tenant isolation and
the `master:write` permission. File rows are inserted directly (what the reading stores)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.onboarding_import import OnboardingImportFile
from tests.integration.conftest import Workspace
from tests.integration.onboarding.conftest import API, code, new_batch, ok, system_ctx

pytestmark = pytest.mark.integration


async def add_file(
    ws: Workspace,
    batch_id: str,
    name: str,
    doc_type: str | None,
    *,
    proposals: int = 1,
    status: str = "read",
    source_kind: str = "pdf",
    pages: int | None = 1,
    read_at: datetime = datetime(2026, 1, 1, tzinfo=UTC),
) -> uuid.UUID:
    row = OnboardingImportFile(
        tenant_id=ws.tenant_id,
        onboarding_import_id=uuid.UUID(batch_id),
        filename=name,
        mime_type="application/pdf",
        size_bytes=100,
        file_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        file_key=f"onboarding/{name}",
        source_kind=source_kind,
        status=status,
        doc_type=doc_type,
        page_count=pages,
        proposals_count=proposals,
        read_at=read_at,
    )
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        s.add(row)
        await s.flush()
        return row.id


async def test_candidates_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    bid = batch["id"]
    await add_file(ws, bid, "pl-1.pdf", "Packing List", proposals=2)
    best = await add_file(ws, bid, "pl-2.pdf", "PL", proposals=7)
    await add_file(ws, bid, "inv-1.pdf", "Commercial Invoice", proposals=4)
    await add_file(ws, bid, "inv-2.pdf", "CI", proposals=1)
    invoice = await add_file(ws, bid, "inv-3.pdf", "invoice", proposals=9)
    await add_file(ws, bid, "bl-1.pdf", "Bill of Lading")
    await add_file(ws, bid, "bl-2.pdf", "BL")
    await add_file(ws, bid, "scan.pdf", "Proforma Invoice", status="needs_manual")
    await add_file(ws, bid, "pi.pdf", "Proforma Invoice")

    body: dict[str, Any] = ok(
        await client.get(f"{API}/{bid}/template-candidates", headers=ws.headers())
    )
    assert body == {
        "items": [
            {
                "doc_type": "commercial_invoice",
                "files": 3,
                "sample_file_id": str(invoice),
                "filename": "inv-3.pdf",
                "page_count": 1,
            },
            {
                "doc_type": "packing_list",
                "files": 2,
                "sample_file_id": str(best),
                "filename": "pl-2.pdf",
                "page_count": 1,
            },
        ]
    }


async def test_empty_while_nothing_qualifies(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    await add_file(ws, batch["id"], "a.pdf", None)
    r = await client.get(f"{API}/{batch['id']}/template-candidates", headers=ws.headers())
    assert ok(r) == {"items": []}


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    batch = await new_batch(client, ws)
    r = await client.get(f"{API}/{batch['id']}/template-candidates", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert code(r) == "onboarding_import_not_found"
    missing = await client.get(f"{API}/{uuid.uuid4()}/template-candidates", headers=ws.headers())
    assert missing.status_code == 404


@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_without_master_write_is_403(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    batch = await new_batch(client, ws)
    h = await ws.add_member(role)
    r = await client.get(f"{API}/{batch['id']}/template-candidates", headers=h)
    assert r.status_code == 403, r.text


async def test_equal_proposals_latest_read_wins(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    bid = batch["id"]
    await add_file(
        ws, bid, "old.pdf", "Quotation", proposals=12, read_at=datetime(2025, 12, 1, tzinfo=UTC)
    )
    newer = await add_file(
        ws, bid, "new.pdf", "COO_PREF", proposals=12, read_at=datetime(2026, 2, 1, tzinfo=UTC)
    )
    await add_file(ws, bid, "coo.pdf", "COO", proposals=1)
    await add_file(
        ws, bid, "q.pdf", "Quote", proposals=12, read_at=datetime(2026, 2, 1, tzinfo=UTC)
    )
    body = ok(await client.get(f"{API}/{bid}/template-candidates", headers=ws.headers()))
    by_type = {i["doc_type"]: i for i in body["items"]}
    assert by_type["quotation"]["filename"] == "q.pdf"  # later read_at than old.pdf
    assert by_type["certificate_of_origin"]["sample_file_id"] == str(newer)
    assert [i["doc_type"] for i in body["items"]] == ["quotation", "certificate_of_origin"]
