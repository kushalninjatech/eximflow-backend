"""Onboarding import API (#682, IMX-05): batches, upload with scan and classification, file
content, close, tenant isolation and permissions."""

from __future__ import annotations

import hashlib
import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.base import ScannerUnavailableError, ScanResult
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.config import get_settings
from app.core.constants import Role, TaskQueueName
from app.core.onboarding_constants import READ_FILE_TASK
from tests.integration.conftest import Workspace
from tests.integration.onboarding.conftest import (
    API,
    CSV,
    DOCX,
    INFECTED,
    OTHER_XML,
    PDF,
    PNG,
    TALLY,
    TIFF,
    XLSX,
    code,
    events,
    new_batch,
    ok,
    rows,
    system_ctx,
    upload,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------- AC1


async def test_create_get_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(API, json={"name": "Last year's export files"}, headers=ws.headers())
    batch = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert batch["status"] == "open"
    assert batch["home_country"] == "IN"
    assert batch["budget_usd"] == "5.0000"
    assert batch["cost_usd"] == "0.0000"
    assert batch["reading"] is False
    assert batch["files"] == {
        "queued": 0,
        "reading": 0,
        "read": 0,
        "needs_manual": 0,
        "failed": 0,
        "total": 0,
    }
    assert batch["proposals"] == {"proposed": 0, "created": 0, "linked": 0, "rejected": 0}
    assert batch["proposals_by_kind"] == {}
    assert batch["ai"] == {"enabled": False, "reason": "feature_off_for_deployment"}
    assert batch["created_by"] is not None
    assert batch["version"] == 1

    got = await client.get(f"{API}/{batch['id']}", headers=ws.headers())
    assert ok(got)["id"] == batch["id"]
    assert got.headers["ETag"] == 'W/"1"'

    audit = await rows(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'onboarding_import' AND subject_id = :id",
        id=uuid.UUID(batch["id"]),
    )
    assert [a[0] for a in audit] == ["create"]
    assert await events(ws, batch["id"], "onboarding_import.created") == [
        {"name": "Last year's export files"}
    ]

    second = await new_batch(client, ws, "Second")
    third = await new_batch(client, ws, "Third")
    page = ok(await client.get(API, params={"limit": 2}, headers=ws.headers()))
    assert [b["id"] for b in page["items"]] == [third["id"], second["id"]]
    assert page["next_cursor"]
    rest = ok(await client.get(API, params={"cursor": page["next_cursor"]}, headers=ws.headers()))
    assert [b["id"] for b in rest["items"]] == [batch["id"]]
    assert rest["next_cursor"] is None

    missing = await client.get(f"{API}/{uuid.uuid4()}", headers=ws.headers())
    assert missing.status_code == 404
    assert code(missing) == "onboarding_import_not_found"
    invalid = await client.post(API, json={"name": ""}, headers=ws.headers())
    assert invalid.status_code == 422


async def test_create_is_idempotent_with_key(client: httpx.AsyncClient, ws: Workspace) -> None:
    headers = {**ws.headers(), "Idempotency-Key": f"onb-{uuid.uuid4()}"}
    first = ok(await client.post(API, json={"name": "Old files"}, headers=headers), 201)
    again = await client.post(API, json={"name": "Old files"}, headers=headers)
    assert ok(again, 201)["id"] == first["id"]
    assert again.headers["ETag"] == 'W/"1"'
    listed = ok(await client.get(API, headers=ws.headers()))
    assert [b["id"] for b in listed["items"]] == [first["id"]]
    other_body = await client.post(API, json={"name": "Different"}, headers=headers)
    assert other_body.status_code == 409


# ---------------------------------------------------------------- AC2


async def test_upload_classifies_and_queues(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue, storage: FakeStorage
) -> None:
    batch = await new_batch(client, ws)
    files = [
        ("INV-2025-118.pdf", PDF),
        ("scan.tif", TIFF),
        ("photo.png", PNG),
        ("buyers.xlsx", XLSX),
        ("buyers.CSV", CSV),
        ("masters.xml", TALLY),
        ("notes.docx", DOCX),
        ("catalog.xml", OTHER_XML),
    ]
    items = ok(await upload(client, ws, batch["id"], files), 201)["items"]
    assert [i["filename"] for i in items] == [name for name, _ in files]
    assert [(i["source_kind"], i["status"], i["reason"]) for i in items] == [
        ("pdf", "queued", None),
        ("image", "queued", None),
        ("image", "queued", None),
        ("spreadsheet", "queued", None),
        ("spreadsheet", "queued", None),
        ("tally_xml", "queued", None),
        ("unsupported", "failed", "unsupported_type"),
        ("unsupported", "failed", "unsupported_type"),
    ]
    assert items[6]["message"]
    assert items[0]["mime_type"] == "application/pdf"
    assert items[1]["mime_type"] == "image/tiff"
    assert items[0]["size_bytes"] == len(PDF)

    # Only the queued files are stored, under onboarding/{batch}/{sha256}/{name}.
    stored = await storage.list_keys(system_ctx(ws), "onboarding/")
    assert len(stored) == 6
    sha = hashlib.sha256(PDF).hexdigest()
    assert f"onboarding/{batch['id']}/{sha}/INV-2025-118.pdf" in stored
    keys = await rows(
        ws,
        "SELECT filename, file_key, file_sha256, created_by FROM onboarding_import_files "
        "WHERE onboarding_import_id = :id",
        id=uuid.UUID(batch["id"]),
    )
    by_name = {k[0]: k for k in keys}
    assert by_name["notes.docx"][1] == ""
    assert by_name["INV-2025-118.pdf"][2] == sha
    assert by_name["INV-2025-118.pdf"][3] == ws.owner_id

    # One read_file task per queued row, after commit, on ai_heavy, as the SYSTEM actor.
    tasks = [t for t in queue.enqueued if t.task == READ_FILE_TASK]
    assert sorted(t.payload["file_id"] for t in tasks) == sorted(
        i["id"] for i in items if i["status"] == "queued"
    )
    assert {t.queue for t in tasks} == {TaskQueueName.AI_HEAVY}
    assert {t.ctx.actor_type.value for t in tasks} == {"system"}
    assert {t.ctx.tenant_id for t in tasks} == {ws.tenant_id}

    added = await events(ws, batch["id"], "onboarding_import.files_added")
    assert len(added) == 1
    assert added[0]["queued"] == 6
    assert sorted(added[0]["file_ids"]) == sorted(i["id"] for i in items)

    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["reading"] is True
    assert got["files"]["queued"] == 6
    assert got["files"]["failed"] == 2
    assert got["files"]["total"] == 8

    listed = ok(await client.get(f"{API}/{batch['id']}/files", headers=ws.headers()))
    assert [i["id"] for i in listed["items"]] == [i["id"] for i in items]
    failed = ok(
        await client.get(
            f"{API}/{batch['id']}/files", params={"status": "failed"}, headers=ws.headers()
        )
    )
    assert [i["filename"] for i in failed["items"]] == ["notes.docx", "catalog.xml"]
    paged = ok(
        await client.get(f"{API}/{batch['id']}/files", params={"limit": 3}, headers=ws.headers())
    )
    assert len(paged["items"]) == 3
    assert paged["next_cursor"]


async def test_bad_files_fail_alone(
    client: httpx.AsyncClient,
    ws: Workspace,
    queue: FakeTaskQueue,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "document_max_bytes", 200)
    monkeypatch.setattr(get_settings(), "import_max_bytes", 50)
    batch = await new_batch(client, ws)
    big_pdf = b"%PDF-1.4\n" + b"x" * 300
    big_csv = b"name\n" + b"synthetic,\n" * 10
    files = [
        ("infected.pdf", INFECTED),
        ("huge.pdf", big_pdf),
        ("huge.csv", big_csv),
        ("notes.docx", DOCX),
        ("good.pdf", PDF),
    ]
    items = ok(await upload(client, ws, batch["id"], files), 201)["items"]
    assert [(i["status"], i["reason"]) for i in items] == [
        ("failed", "virus_found"),
        ("failed", "too_large"),
        ("failed", "too_large"),
        ("failed", "unsupported_type"),
        ("queued", None),
    ]
    assert items[1]["size_bytes"] == len(big_pdf)
    assert items[2]["source_kind"] == "spreadsheet"
    found = await rows(
        ws,
        "SELECT filename, file_key, file_sha256, size_bytes FROM onboarding_import_files "
        "WHERE onboarding_import_id = :id AND status = 'failed'",
        id=uuid.UUID(batch["id"]),
    )
    assert {r[1] for r in found} == {""}
    infected = next(r for r in found if r[0] == "infected.pdf")
    assert infected[2] == hashlib.sha256(INFECTED).hexdigest()
    assert infected[3] == len(INFECTED)
    stored = await storage.list_keys(system_ctx(ws), "onboarding/")
    assert len(stored) == 1
    assert stored[0].endswith("/good.pdf")
    assert [t.payload["file_id"] for t in queue.enqueued] == [items[4]["id"]]

    # An empty file can't be a row (size_bytes > 0): the upload is refused, nothing stored.
    assert ok(await upload(client, ws, batch["id"], [("good.pdf", PDF)]), 201)["skipped"] == []


async def test_empty_files_are_skipped(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue, storage: FakeStorage
) -> None:
    batch = await new_batch(client, ws)
    # An empty file can't be a row (size_bytes > 0): it is skipped, the others proceed.
    body = ok(await upload(client, ws, batch["id"], [("blank.pdf", b""), ("other.png", PNG)]), 201)
    assert [(i["filename"], i["status"]) for i in body["items"]] == [("other.png", "queued")]
    assert body["skipped"] == [
        {
            "filename": "blank.pdf",
            "reason": "empty",
            "message": "This file is empty.",
        }
    ]
    assert len(await storage.list_keys(system_ctx(ws), "onboarding/")) == 1
    assert len(queue.enqueued) == 1
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["files"]["total"] == 1

    # Only empty files: refused, nothing stored.
    all_empty = await upload(client, ws, batch["id"], [("a.pdf", b""), ("b.csv", b"")])
    assert all_empty.status_code == 422
    assert code(all_empty) == "empty_file"
    assert len(await storage.list_keys(system_ctx(ws), "onboarding/")) == 1
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["files"]["total"] == 1

    none = await client.post(f"{API}/{batch['id']}/files", headers=ws.headers())
    assert none.status_code == 422
    assert code(none) == "no_files"


async def test_scanner_unavailable_stores_nothing(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    class Down:
        async def scan(self, data: bytes, filename: str) -> ScanResult:
            raise ScannerUnavailableError("synthetic outage")

    batch = await new_batch(client, ws)
    app.dependency_overrides[get_upload_scanner] = lambda: Down()
    r = await upload(client, ws, batch["id"], [("good.pdf", PDF)])
    assert r.status_code == 503
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["files"]["total"] == 0


async def test_same_file_twice_is_one_row(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    batch = await new_batch(client, ws)
    items = ok(
        await upload(client, ws, batch["id"], [("a.pdf", PDF), ("copy-of-a.pdf", PDF)]), 201
    )["items"]
    assert len(items) == 2
    assert items[0]["id"] == items[1]["id"]
    again = ok(await upload(client, ws, batch["id"], [("again.pdf", PDF)]), 201)["items"]
    assert again[0]["id"] == items[0]["id"]
    assert again[0]["filename"] == "a.pdf"
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["files"]["total"] == 1
    assert len(queue.enqueued) == 1
    assert len(await events(ws, batch["id"], "onboarding_import.files_added")) == 1


# ---------------------------------------------------------------- AC3


async def test_closed_batch_refuses_files(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    closed = await client.post(
        f"{API}/{batch['id']}/close", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert ok(closed)["status"] == "closed"
    r = await upload(client, ws, batch["id"], [("late.pdf", PDF)])
    assert r.status_code == 409
    assert code(r) == "onboarding_import_closed"


async def test_batch_file_limit(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    queue: FakeTaskQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "onboarding_max_files_per_batch", 3)
    monkeypatch.setattr(get_settings(), "onboarding_max_files_per_request", 4)
    batch = await new_batch(client, ws)
    ok(await upload(client, ws, batch["id"], [("1.pdf", PDF), ("2.png", PNG)]), 201)
    keys_before = await storage.list_keys(system_ctx(ws), "onboarding/")
    tasks_before = len(queue.enqueued)

    r = await upload(client, ws, batch["id"], [("3.tif", TIFF), ("4.csv", CSV)])
    assert r.status_code == 422
    assert code(r) == "onboarding_import_too_many_files"
    assert await storage.list_keys(system_ctx(ws), "onboarding/") == keys_before
    assert len(queue.enqueued) == tasks_before
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["files"]["total"] == 2

    # A file already in the batch doesn't count again; one more new one still fits.
    ok(await upload(client, ws, batch["id"], [("1-again.pdf", PDF), ("3.tif", TIFF)]), 201)

    per_request = await upload(client, ws, batch["id"], [(f"{n}.pdf", PDF) for n in range(5)])
    assert per_request.status_code == 422
    assert code(per_request) == "onboarding_import_too_many_files_in_request"


async def test_close_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    url = f"{API}/{batch['id']}/close"
    ok(await upload(client, ws, batch["id"], [("a.pdf", PDF)]), 201)

    no_header = await client.post(url, headers=ws.headers())
    assert no_header.status_code == 428
    reading = await client.post(url, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert reading.status_code == 409
    assert code(reading) == "onboarding_import_reading"

    await rows(
        ws,
        "UPDATE onboarding_import_files SET status = 'needs_manual' "
        "WHERE onboarding_import_id = :id RETURNING id",
        id=uuid.UUID(batch["id"]),
    )
    stale = await client.post(url, headers={**ws.headers(), "If-Match": 'W/"7"'})
    assert stale.status_code == 412
    closed = await client.post(url, headers={**ws.headers(), "If-Match": 'W/"1"'})
    body = ok(closed)
    assert body["status"] == "closed"
    assert body["closed_at"] is not None
    assert body["version"] == 2
    assert closed.headers["ETag"] == 'W/"2"'
    assert len(await events(ws, batch["id"], "onboarding_import.closed")) == 1

    # Status before version: closing again with the old ETag is the meaningful 409.
    again = await client.post(url, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert again.status_code == 409
    assert code(again) == "onboarding_import_closed"


# ---------------------------------------------------------------- AC4


async def test_content_download_headers(client: httpx.AsyncClient, ws: Workspace) -> None:
    batch = await new_batch(client, ws)
    items = ok(
        await upload(
            client,
            ws,
            batch["id"],
            [("INV 2025 118.pdf", PDF), ("buyers.csv", CSV), ("masters.xml", TALLY)],
        ),
        201,
    )["items"]
    base = f"{API}/{batch['id']}/files"

    pdf = await client.get(f"{base}/{items[0]['id']}/content", headers=ws.headers())
    assert pdf.status_code == 200
    assert pdf.content == PDF
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("attachment;")
    assert pdf.headers["x-content-type-options"] == "nosniff"

    for item, data in ((items[1], CSV), (items[2], TALLY)):
        r = await client.get(f"{base}/{item['id']}/content", headers=ws.headers())
        assert r.status_code == 200
        assert r.content == data
        assert r.headers["content-type"] == "application/octet-stream"
        assert "html" not in r.headers["content-type"]
        assert r.headers["content-disposition"].startswith("attachment;")
        assert r.headers["x-content-type-options"] == "nosniff"

    failed = ok(await upload(client, ws, batch["id"], [("x.pdf", INFECTED)]), 201)["items"][0]
    not_stored = await client.get(f"{base}/{failed['id']}/content", headers=ws.headers())
    assert not_stored.status_code == 404
    assert code(not_stored) == "file_not_stored"

    other = await new_batch(client, ws, "Other")
    wrong_batch = await client.get(
        f"{API}/{other['id']}/files/{items[0]['id']}/content", headers=ws.headers()
    )
    assert wrong_batch.status_code == 404
    assert code(wrong_batch) == "file_not_found"


# ---------------------------------------------------------------- AC7, AC8


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "onboarding_max_files_per_request", 2)
    batch = await new_batch(client, ws)
    item = ok(await upload(client, ws, batch["id"], [("a.pdf", PDF)]), 201)["items"][0]
    b = other_ws.headers()
    base = f"{API}/{batch['id']}"
    responses = [
        await client.get(base, headers=b),
        await client.get(f"{base}/files", headers=b),
        await client.get(f"{base}/files/{item['id']}/content", headers=b),
        await upload(client, other_ws, batch["id"], [("b.pdf", PNG)], headers=b),
        # Over the per-request limit too: the batch is looked up first.
        await upload(
            client,
            other_ws,
            batch["id"],
            [("1.png", PNG), ("2.tif", TIFF), ("3.csv", CSV)],
            headers=b,
        ),
        await client.post(f"{base}/close", headers={**b, "If-Match": 'W/"1"'}),
    ]
    for r in responses:
        assert r.status_code == 404, r.text
        assert code(r) == "onboarding_import_not_found"
    assert ok(await client.get(API, headers=b))["items"] == []


@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_without_master_write_is_403(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    batch = await new_batch(client, ws)
    item = ok(await upload(client, ws, batch["id"], [("a.pdf", PDF)]), 201)["items"][0]
    h = await ws.add_member(role)
    base = f"{API}/{batch['id']}"
    responses = [
        await client.post(API, json={"name": "x"}, headers=h),
        await client.get(API, headers=h),
        await client.get(base, headers=h),
        await upload(client, ws, batch["id"], [("b.pdf", PNG)], headers=h),
        await client.get(f"{base}/files", headers=h),
        await client.get(f"{base}/files/{item['id']}/content", headers=h),
        await client.post(f"{base}/close", headers={**h, "If-Match": 'W/"1"'}),
    ]
    for r in responses:
        assert r.status_code == 403, r.text
