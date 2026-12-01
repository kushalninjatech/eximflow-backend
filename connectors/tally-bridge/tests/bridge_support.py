"""Helpers for the bridge tests (imported by name: `tests/` is on the test path)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "eftb_k4x9m2q7z1w8.Synthetic-Secret_0123456789abcdefghijklmnopq"
COMPANY = "Meridian Exports Synthetic Pvt Ltd"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def contract(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "contract" / name).read_text(encoding="utf-8"))
    return data


class FakeApi:
    """EximFlow's three bridge routes behind an httpx.MockTransport: leases come from a queue
    (an empty lease once it runs out), registrations and reports are recorded."""

    def __init__(self, *leases: dict[str, Any]) -> None:
        self.leases: list[dict[str, Any]] = list(leases)
        self.registers: list[dict[str, Any]] = []
        self.reports: list[tuple[str, dict[str, Any]]] = []
        self.report_status = 200
        self.lease_status = 200
        self.lease_count = 0
        self.on_lease: Callable[[int], None] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1/bridge/tally")
        if path == "/register":
            self.registers.append(json.loads(request.content))
            return httpx.Response(200, json={"bridge_id": "0193a9f0-1c00-7000-8000-0000000000ff"})
        if path == "/jobs":
            self.lease_count += 1
            if self.on_lease is not None:
                self.on_lease(self.lease_count)
            if self.lease_status != 200:
                return httpx.Response(self.lease_status)
            lease = self.leases.pop(0) if self.leases else {"jobs": [], "poll_after_s": 30}
            return httpx.Response(200, json=lease)
        if path.endswith("/result"):
            job_id = path.split("/")[2]
            body: dict[str, Any] = json.loads(request.content)
            self.reports.append((job_id, body))
            if self.report_status != 200:
                return httpx.Response(self.report_status, json={"code": "job_already_reported"})
            return httpx.Response(200, json={"job_id": job_id, "status": "completed"})
        return httpx.Response(404)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def reported_items(self) -> list[dict[str, Any]]:
        return [item for _, body in self.reports for item in body["items"]]
