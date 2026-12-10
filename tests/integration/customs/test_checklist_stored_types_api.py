"""The customs checklist stays renderable-only (#812): a Word file is refused with 415."""

from __future__ import annotations

import httpx
import pytest

from app.clients.storage.fake import FakeStorage
from app.core import copy
from tests import stored_types_support as s
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import API, make_shipment, ok

pytestmark = pytest.mark.asyncio


async def test_checklist_still_needs_a_readable_file(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.post(
        f"{API}/shipments/{sid}/customs-job/checklists",
        files={"file": ("checklist.docx", s.DOCX, "application/octet-stream")},
        headers=ws.headers(),
    )
    assert r.status_code == 415, r.text
    assert r.json()["detail"] == copy.DOCUMENTS["unsupported_type"]
    assert storage.objects == {}
    docs = await ok(await client.get(f"{API}/documents", headers=ws.headers()))
    assert docs["items"] == []
