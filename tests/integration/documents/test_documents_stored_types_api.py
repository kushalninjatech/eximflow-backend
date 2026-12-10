"""HEIC, DOCX, XLSX, MSG and EML uploads (#812): stored as uploaded, never rendered."""

from __future__ import annotations

from urllib.parse import unquote

import httpx
import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.fake import FakeStorage
from app.core import copy
from app.core.constants import Role
from app.services.document_service import object_key
from tests import stored_types_support as s
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import URL
from tests.synthetic_documents import pdf


async def put(
    client: httpx.AsyncClient, ws: Workspace, data: bytes, filename: str, **kw: object
) -> httpx.Response:
    headers = kw.get("headers") or ws.headers()
    assert isinstance(headers, dict)
    return await client.post(
        URL,
        files={"file": (filename, data, "application/octet-stream")},
        data={"document_type_code": "OTHER", "source": "manual"},
        headers=headers,
    )


@pytest.mark.parametrize("name", sorted(s.STORED))
async def test_stored_only_types_are_stored_without_rendering(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    queue: FakeTaskQueue,
    name: str,
) -> None:
    data, mime, filename = s.STORED[name]
    r = await put(client, ws, data, filename)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["mime_type"] == mime
    assert body["original_filename"] == filename
    assert body["render_status"] == "failed"
    assert body["render_error"] == copy.DOCUMENTS["no_preview"]
    assert body["version"] == 1
    assert body["is_current"] is True
    key = f"tenants/{ws.tenant_id}/{object_key(body['sha256'])}"
    assert storage.objects[key] == (data, mime)
    assert queue.enqueued == []

    audit = (
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "document", "subject_id": body["id"]},
            headers=ws.headers(),
        )
    ).json()["items"]
    assert [a["summary"] for a in audit] == [f"Uploaded {filename}"]
    feed = (
        await client.get(
            "/api/v1/activity", params={"subject_type": "document"}, headers=ws.headers()
        )
    ).json()["items"]
    assert "document.uploaded" in {e["type"] for e in feed}

    dl = await client.get(f"{URL}/{body['id']}/download", headers=ws.headers())
    assert dl.status_code == 200, dl.text
    assert dl.json()["url"]
    disposition = unquote(dl.json()["url"])
    assert "attachment" in disposition
    assert f'filename="{filename.rsplit(".", 1)[0]}.{filename.rsplit(".", 1)[1]}"' in disposition

    # A PDF in the same workspace still renders.
    p = await put(client, ws, pdf([["x"]]), "x.pdf")
    assert p.json()["render_status"] == "pending"
    assert len(queue.enqueued) == 1


async def test_the_bytes_decide_not_the_name(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    body = (await put(client, ws, s.DOCX, "invoice.pdf")).json()
    assert body["mime_type"] == s.DOCX_MIME
    assert body["original_filename"] == "invoice.pdf"
    nameless = await client.post(
        URL,
        files={"file": (" . ", s.EML, "application/octet-stream")},
        headers=ws.headers(),
    )
    assert nameless.status_code == 201, nameless.text
    assert nameless.json()["original_filename"] == "document.eml"
    again = await put(client, ws, s.DOCX, "invoice.pdf")
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]
    assert queue.enqueued == []


async def test_render_again_does_nothing_for_a_stored_only_file(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    body = (await put(client, ws, s.XLSX, "sheet.xlsx")).json()
    r = await client.post(f"{URL}/{body['id']}/render", headers=ws.headers())
    assert r.status_code == 202
    assert r.json()["render_status"] == "failed"
    assert r.json()["render_error"] == copy.DOCUMENTS["no_preview"]
    assert queue.enqueued == []


@pytest.mark.parametrize(
    ("data", "filename"), [(s.DOCM, "m.docm"), (s.DOC, "old.doc"), (b"<html>x</html>", "a.html")]
)
async def test_unsupported_upload_lists_the_accepted_types(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    queue: FakeTaskQueue,
    data: bytes,
    filename: str,
) -> None:
    r = await put(client, ws, data, filename)
    assert r.status_code == 415
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["detail"] == copy.DOCUMENTS["unsupported_upload_type"]
    assert storage.objects == {}
    assert queue.enqueued == []


async def test_other_workspace_and_role_without_write(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    body = (await put(client, ws, s.DOCX, "survey.docx")).json()
    for path in ("", "/download"):
        r = await client.get(f"{URL}/{body['id']}{path}", headers=other_ws.headers())
        assert r.status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{body['id']}", headers=viewer)).status_code == 200
    assert (await put(client, ws, s.XLSX, "x.xlsx", headers=viewer)).status_code == 403


async def test_download_forces_the_detected_extension(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = (await put(client, ws, s.EML, "x.hta")).json()
    assert body["original_filename"] == "x.hta"
    dl = await client.get(f"{URL}/{body['id']}/download", headers=ws.headers())
    disposition = unquote(dl.json()["url"])
    assert "attachment" in disposition
    assert 'filename="x.eml"' in disposition
    assert "x.hta" not in disposition
    msg = (await put(client, ws, s.MSG, "macro.xls")).json()
    dl = await client.get(f"{URL}/{msg['id']}/download", headers=ws.headers())
    assert 'filename="macro.msg"' in unquote(dl.json()["url"])
