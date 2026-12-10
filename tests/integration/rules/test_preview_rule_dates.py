"""The required-documents preview reads the rules in force on a day: the request's, else today in
the workspace's zone (#732, ADR 0285 amendment)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace

PREVIEW = "/api/v1/required-documents/preview"
FOOD = {"origin_country": "IN", "destination_country": "CN", "product_flags": ["food"]}


def gacc_reasons(body: dict[str, Any]) -> list[str]:
    [row] = [d for d in body["documents"] if d["document_type_code"] == "REG_GACC_FOOD"]
    return [r["rule_key"] for r in row["reasons"]]


@pytest.mark.parametrize(
    ("facts", "frozen", "day", "rules"),
    [
        ({"on_date": "2026-05-15"}, datetime(2026, 7, 1, 12, tzinfo=UTC), "2026-05-15", "248"),
        ({"on_date": "2026-05-31"}, datetime(2026, 7, 1, 12, tzinfo=UTC), "2026-05-31", "248"),
        ({"on_date": "2026-06-01"}, datetime(2026, 5, 1, 12, tzinfo=UTC), "2026-06-01", "280"),
        ({}, datetime(2026, 7, 1, 12, tzinfo=UTC), "2026-07-01", "280"),
    ],
)
async def test_ac5_preview_uses_the_given_date_else_today(
    client: httpx.AsyncClient,
    ws: Workspace,
    facts: dict[str, Any],
    frozen: datetime,
    day: str,
    rules: str,
) -> None:
    with clock.frozen_at(frozen):
        r = await client.post(PREVIEW, json={"facts": {**FOOD, **facts}}, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["on_date"] == day
    assert gacc_reasons(body) == [f"cn.dest.gacc_{rules}"]
