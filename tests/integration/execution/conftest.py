"""Shipment execution (C2) on the real test database: storage, queue and scanner are fakes and
the PDF renderer is the HTML-only fake, as for the compose tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    URL,
    add_booking,
    add_line,
    iso,
    make_party,
    make_shipment,
)

__all__ = ["T0", "URL", "add_booking", "add_line", "iso", "make_party", "make_shipment"]


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: HtmlOnlyRenderer()
    return app


async def call(
    client: httpx.AsyncClient,
    ws: Workspace,
    method: str,
    url: str,
    body: Any = None,
    *,
    code: int = 200,
    headers: dict[str, str] | None = None,
) -> Any:
    r = await client.request(method, url, json=body, headers={**ws.headers(), **(headers or {})})
    assert r.status_code == code, r.text
    return r.json() if r.content else None


async def container(
    client: httpx.AsyncClient, ws: Workspace, sid: str, number: str | None, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {"size_type": "22G1", "tare_weight": "2200", "weight_unit": "KGM", **kw}
    if number is not None:
        body["container_number"] = number
    data: dict[str, Any] = await call(client, ws, "POST", f"{URL}/{sid}/containers", body, code=201)
    return data


async def stuff(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    container_id: str,
    line_id: str,
    packages: int,
    gross: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"shipment_line_id": line_id, "packages_count": packages, **kw}
    if gross is not None:
        body.update(gross_weight=gross, weight_unit="KGM")
    data: dict[str, Any] = await call(
        client, ws, "POST", f"{URL}/{sid}/containers/{container_id}/contents", body, code=201
    )
    return data


async def booked(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    """A shipment with one cargo line (800 bags, 20 400 kg gross) and a confirmed booking."""
    s = await make_shipment(client, ws, **kw)
    sid = s["id"]
    line = await add_line(client, ws, sid)
    booking = await add_booking(client, ws, sid, status="confirmed", booking_number="BKG-SYN-1")
    return {"shipment": s, "id": sid, "line": line, "booking": booking}


def later(days: float) -> str:
    return iso(T0 + timedelta(days=days))
