"""Shared steps of the import wizard over HTTP (ADR 0106). Synthetic data only."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from typing import Any

import httpx
from openpyxl import Workbook

from tests.integration.conftest import Workspace

URL = "/api/v1/imports"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def csv_bytes(rows: Iterable[Sequence[object]]) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode("utf-8")


def xlsx_bytes(rows: Iterable[Sequence[object]]) -> bytes:
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    for row in rows:
        sheet.append(list(row))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def upload(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    data: bytes,
    *,
    kind: str,
    name: str = "upload.csv",
) -> dict[str, Any]:
    media = XLSX if name.endswith(".xlsx") else "text/csv"
    r = await client.post(
        URL, files={"file": (name, io.BytesIO(data), media)}, data={"kind": kind}, headers=headers
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def mapping_from(proposal: list[dict[str, Any]], **by_header: str) -> dict[str, Any]:
    """The proposal's fields, with `by_header` choices for columns a person maps by hand
    (header -> field); anything unmapped or ambiguous is ignored."""
    columns = []
    for p in proposal:
        field = by_header.get(p["header"])
        if field is None:
            field = p["field"] if p["field"] and not p["ambiguous"] else "ignore"
        columns.append({"column": p["column"], "field": field})
    return {"columns": columns}


async def confirm_mapping(
    client: httpx.AsyncClient, headers: dict[str, str], created: dict[str, Any], **by_header: str
) -> dict[str, Any]:
    r = await client.post(
        f"{URL}/{created['id']}/confirm-mapping",
        json=mapping_from(created["proposal"], **by_header),
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def rows(
    client: httpx.AsyncClient, headers: dict[str, str], import_id: str, *statuses: str
) -> list[dict[str, Any]]:
    """Every row (all pages), optionally only in `statuses`."""
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params: list[tuple[str, str]] = [("limit", "200"), *(("status", s) for s in statuses)]
        if cursor:
            params.append(("cursor", cursor))
        r = await client.get(f"{URL}/{import_id}/rows", params=params, headers=headers)
        assert r.status_code == 200, r.text
        page = r.json()
        out.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return out


async def fix(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    import_id: str,
    row: dict[str, Any],
    values: dict[str, str | None],
) -> httpx.Response:
    return await client.patch(
        f"{URL}/{import_id}/rows/{row['row_number']}",
        json={"values": values},
        headers={**headers, "If-Match": f'W/"{row["version"]}"'},
    )


async def confirm(
    client: httpx.AsyncClient, headers: dict[str, str], import_id: str
) -> dict[str, Any]:
    r = await client.post(f"{URL}/{import_id}/confirm", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def turn_ai_mapping_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    """As an owner would on the AI settings screen (ADR 0080)."""
    r = await client.put(
        "/api/v1/ai/features/import_mapping", json={"enabled": False}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    feature = next(f for f in r.json()["features"] if f["key"] == "import_mapping")
    assert feature["enabled"] is False


def summary(**counts: int) -> dict[str, int]:
    base = {"pending": 0, "valid": 0, "invalid": 0, "duplicate": 0, "created": 0, "skipped": 0}
    return {**base, **counts}
