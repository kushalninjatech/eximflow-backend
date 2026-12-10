"""An import purchase order lists the rules in force on its cargo ready date, else today (#732)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.buying.support import API, PO, Masters, import_po, masters, ok, po_line, post
from tests.integration.conftest import Workspace


def gacc_reasons(body: dict[str, Any]) -> list[str]:
    [row] = [d for d in body["documents"] if d["document_type_code"] == "REG_GACC_FOOD"]
    return [r["rule_key"] for r in row["reasons"]]


@pytest.mark.parametrize(
    ("ready", "frozen", "day", "rule"),
    [
        (date(2026, 5, 15), datetime(2026, 7, 1, 12, tzinfo=UTC), "2026-05-15", "248"),
        (date(2026, 7, 1), datetime(2026, 5, 1, 12, tzinfo=UTC), "2026-07-01", "280"),
        (None, datetime(2026, 7, 1, 12, tzinfo=UTC), "2026-07-01", "280"),
    ],
)
async def test_ac3_import_po_uses_its_cargo_ready_date(
    client: httpx.AsyncClient,
    ws: Workspace,
    ready: date | None,
    frozen: datetime,
    day: str,
    rule: str,
) -> None:
    m: Masters = await masters(client, ws)
    food = await post(
        client,
        f"{API}/products",
        {
            "sku": "FOOD-732",
            "name": "Cumin seeds (synthetic)",
            "category": "chemicals",
            "unit": "KGM",
            "attributes": {"flags": ["food"]},
        },
        ws.headers(),
    )
    extra: dict[str, Any] = {"destination_country": "CN", "supplier_id": m.local_supplier}
    if ready is not None:
        extra["cargo_ready_date"] = ready.isoformat()
    with clock.frozen_at(frozen):
        po = await import_po(client, ws, m, [po_line(food["id"])], **extra)
        body = ok(await client.get(f"{PO}/{po['id']}/requirements", headers=ws.headers()))
    assert body["facts"]["on_date"] == day
    assert gacc_reasons(body) == [f"cn.dest.gacc_{rule}"]
