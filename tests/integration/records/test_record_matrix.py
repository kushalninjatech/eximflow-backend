"""Cross-endpoint contracts of the record framework:

- a person sees files, comments, tasks, interactions and history only on records their role may
  read, on every endpoint, including the ones addressed by the sub-resource's own id;
- versioned sub-resources (comments, a task's checklist) refuse writes without a fresh `If-Match`;
- every list paginates with a cursor and returns each row once.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.support import receivable
from tests.integration.records.conftest import API, member_id, ok, party
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio


def _on(subject_type: str, subject_id: str, **fields: Any) -> dict[str, Any]:
    return {"subject_type": subject_type, "subject_id": subject_id, **fields}


def _match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def _upload(
    client: httpx.AsyncClient, headers: dict[str, str], subject_type: str, subject_id: str
) -> httpx.Response:
    return await client.post(
        f"{API}/files",
        files={"file": ("remittance.pdf", pdf([[f"synthetic {uuid.uuid4()}"]]), "application/pdf")},
        data={"subject_type": subject_type, "subject_id": subject_id},
        headers=headers,
    )


async def _invoice_with_sub_resources(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """An invoice (finance-only) with a task, a comment, a file and a logged call on it."""
    inv = (await receivable(client, ws)).invoice["id"]
    h = ws.headers()
    task = await ok(
        await client.post(
            f"{API}/tasks",
            json=_on("invoice", inv, title="Chase the remittance", checklist=["Call buyer"]),
            headers=h,
        ),
        201,
    )
    comment = await ok(
        await client.post(
            f"{API}/comments", json=_on("invoice", inv, body="Buyer paid short"), headers=h
        ),
        201,
    )
    file = await ok(await _upload(client, h, "invoice", inv), 201)
    await ok(
        await client.post(
            f"{API}/interactions",
            json=_on(
                "invoice", inv, kind="call", occurred_at="2026-11-30T10:00:00Z", summary="Called"
            ),
            headers=h,
        ),
        201,
    )
    return {"invoice": inv, "task": task, "comment": comment, "file": file}


def _every_call(rec: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    inv, task, comment, file = rec["invoice"], rec["task"], rec["comment"], rec["file"]
    on_invoice = {"subject_type": "invoice", "subject_id": inv}
    item = task["checklist"][0]["id"]
    return [
        ("GET", f"{API}/tasks", {"params": on_invoice}),
        ("POST", f"{API}/tasks", {"json": _on("invoice", inv, title="x")}),
        ("GET", f"{API}/tasks/{task['id']}", {}),
        ("PATCH", f"{API}/tasks/{task['id']}", {"json": {"title": "x"}}),
        ("DELETE", f"{API}/tasks/{task['id']}", {}),
        ("POST", f"{API}/tasks/{task['id']}/checklist-items", {"json": {"label": "x"}}),
        (
            "PATCH",
            f"{API}/tasks/{task['id']}/checklist-items/{item}",
            {"json": {"done": True}},
        ),
        ("DELETE", f"{API}/tasks/{task['id']}/checklist-items/{item}", {}),
        ("GET", f"{API}/comments", {"params": on_invoice}),
        ("POST", f"{API}/comments", {"json": _on("invoice", inv, body="x")}),
        ("PATCH", f"{API}/comments/{comment['id']}", {"json": {"body": "x"}}),
        ("DELETE", f"{API}/comments/{comment['id']}", {}),
        ("GET", f"{API}/comments/{comment['id']}/revisions", {}),
        ("GET", f"{API}/files", {"params": on_invoice}),
        (
            "POST",
            f"{API}/file-links",
            {"json": _on("invoice", inv, document_id=file["document_id"])},
        ),
        ("PATCH", f"{API}/file-links/{file['link_id']}", {"json": {"label": "x"}}),
        ("DELETE", f"{API}/file-links/{file['link_id']}", {}),
        ("GET", f"{API}/interactions", {"params": on_invoice}),
        (
            "POST",
            f"{API}/interactions",
            {
                "json": _on(
                    "invoice", inv, kind="note", occurred_at="2026-11-30T10:00:00Z", summary="x"
                )
            },
        ),
        ("GET", f"{API}/audit", {"params": on_invoice}),
    ]


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER])
async def test_a_finance_record_is_closed_on_every_endpoint_to_roles_without_finance_access(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    rec = await _invoice_with_sub_resources(client, ws)
    headers = {**await ws.add_member(role), **_match(1)}
    for method, url, kw in _every_call(rec):
        r = await client.request(method, url, headers=headers, **kw)
        assert r.status_code == 403, (method, url, r.text)
        assert r.headers["content-type"].startswith("application/problem+json")
    upload = await _upload(client, headers, "invoice", rec["invoice"])
    assert upload.status_code == 403, upload.text
    # The workspace-wide task list leaves the invoice's task out rather than refusing.
    mine = await ok(await client.get(f"{API}/tasks", headers=headers))
    assert rec["task"]["id"] not in {t["id"] for t in mine["items"]}
    # Nothing was changed by the refused writes.
    task = await ok(await client.get(f"{API}/tasks/{rec['task']['id']}", headers=ws.headers()))
    assert (task["title"], task["version"]) == ("Chase the remittance", 1)


async def test_finance_reads_and_works_on_its_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await _invoice_with_sub_resources(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    for method, url, kw in _every_call(rec):
        if method == "GET":
            r = await client.request(method, url, headers=finance, **kw)
            assert r.status_code == 200, (url, r.text)
    files = await ok(
        await client.get(
            f"{API}/files",
            params={"subject_type": "invoice", "subject_id": rec["invoice"]},
            headers=finance,
        )
    )
    assert [f["link_id"] for f in files["items"]] == [rec["file"]["link_id"]]
    task = rec["task"]
    r = await client.patch(
        f"{API}/tasks/{task['id']}",
        json={"status": "done"},
        headers={**finance, **_match(task["version"])},
    )
    assert (await ok(r))["status"] == "done"
    await ok(
        await client.post(
            f"{API}/comments", json=_on("invoice", rec["invoice"], body="Noted"), headers=finance
        ),
        201,
    )
    # Files are documents: attaching one needs document access, which finance doesn't have.
    assert (await _upload(client, finance, "invoice", rec["invoice"])).status_code == 403


async def test_comment_and_checklist_writes_need_a_fresh_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    h = ws.headers()
    comment = await ok(
        await client.post(f"{API}/comments", json=_on("party", p["id"], body="v1"), headers=h),
        201,
    )
    url = f"{API}/comments/{comment['id']}"
    assert (await client.patch(url, json={"body": "v2"}, headers=h)).status_code == 428
    assert (await client.delete(url, headers=h)).status_code == 428
    r = await client.patch(url, json={"body": "v2"}, headers={**h, **_match(9)})
    assert r.status_code == 412
    assert r.json()["details"]["current_version"] == 1
    r = await client.patch(url, json={"body": "v2"}, headers={**h, **_match(1)})
    assert (await ok(r))["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    # The version that was just replaced is stale now.
    assert (await client.delete(url, headers={**h, **_match(1)})).status_code == 412

    task = await ok(
        await client.post(
            f"{API}/tasks", json=_on("party", p["id"], title="t", checklist=["a"]), headers=h
        ),
        201,
    )
    item = task["checklist"][0]["id"]
    items = f"{API}/tasks/{task['id']}/checklist-items"
    assert (await client.post(items, json={"label": "b"}, headers=h)).status_code == 428
    r = await client.patch(f"{items}/{item}", json={"done": True}, headers={**h, **_match(5)})
    assert r.status_code == 412
    r = await client.patch(f"{items}/{item}", json={"done": True}, headers={**h, **_match(1)})
    ticked = await ok(r)
    assert (ticked["checklist_done"], ticked["version"]) == (1, 2)
    r = await client.delete(f"{items}/{uuid.uuid4()}", headers={**h, **_match(2)})
    assert r.status_code == 404


async def _pages(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], **params: Any
) -> list[list[dict[str, Any]]]:
    pages: list[list[dict[str, Any]]] = []
    cursor: str | None = None
    while True:
        query = {**params, "limit": 2, **({"cursor": cursor} if cursor else {})}
        page = await ok(await client.get(url, params=query, headers=headers))
        pages.append(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return pages


async def test_interactions_paginate_newest_first(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    base = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
    for day in range(5):
        await ok(
            await client.post(
                f"{API}/interactions",
                json=_on(
                    "party",
                    p["id"],
                    kind="call",
                    occurred_at=(base + timedelta(days=day)).isoformat(),
                    summary=f"Call {day}",
                ),
                headers=ws.headers(),
            ),
            201,
        )
    pages = await _pages(
        client, f"{API}/interactions", ws.headers(), subject_type="party", subject_id=p["id"]
    )
    assert [len(x) for x in pages] == [2, 2, 1]
    assert [i["summary"] for page in pages for i in page] == [f"Call {d}" for d in range(4, -1, -1)]


async def test_notifications_paginate_and_filter_unread(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = str(await member_id(ws, ops))
    p = await party(client, ws)
    for n in range(5):
        await ok(
            await client.post(
                f"{API}/tasks",
                json=_on("party", p["id"], title=f"Task {n}", assignee_user_id=ops_id),
                headers=ws.headers(),
            ),
            201,
        )
    pages = await _pages(client, f"{API}/notifications", ops)
    flat = [n for page in pages for n in page]
    assert [len(x) for x in pages] == [2, 2, 1]
    assert len({n["id"] for n in flat}) == 5
    assert [n["body"].split(" · ")[0] for n in flat] == [f"Task {n}" for n in range(4, -1, -1)]
    await ok(await client.post(f"{API}/notifications/{flat[0]['id']}/read", headers=ops))
    unread = await _pages(client, f"{API}/notifications", ops, unread=True)
    assert flat[0]["id"] not in {n["id"] for page in unread for n in page}
    assert sum(len(x) for x in unread) == 4
    # Someone else's notification can't be marked read (it doesn't exist for them).
    r = await client.post(f"{API}/notifications/{flat[1]['id']}/read", headers=ws.headers())
    assert r.status_code == 404


async def test_exports_paginate_newest_first(client: httpx.AsyncClient, ws: Workspace) -> None:
    created = [
        (await ok(await client.post(f"{API}/exports", json=body, headers=ws.headers()), 202))["id"]
        for body in (
            {"resource": "parties"},
            {"resource": "products"},
            {"resource": "parties", "format": "xlsx"},
        )
    ]
    pages = await _pages(client, f"{API}/exports", ws.headers())
    assert [len(x) for x in pages] == [2, 1]
    assert [e["id"] for page in pages for e in page] == created[::-1]
    r = await client.get(f"{API}/exports", params={"cursor": "garbage"}, headers=ws.headers())
    assert r.status_code == 400
