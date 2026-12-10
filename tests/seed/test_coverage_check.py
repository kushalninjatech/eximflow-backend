"""#277 the coverage check turns a refused or oddly shaped list into a Gap instead of stopping."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException

from app.seed.coverage import check
from app.seed.demo import DemoClient, DemoWorld
from app.seed.modules.workspaces import DEMO_WORKSPACES


def _world() -> DemoWorld:
    app = FastAPI()

    @app.get("/rows", operation_id="list_rows")
    async def rows() -> dict[str, Any]:
        return {"items": [{"id": 1}]}

    @app.get("/plain", operation_id="list_plain")
    async def plain() -> list[int]:
        return [1, 2]

    @app.get("/refused", operation_id="list_refused")
    async def refused() -> None:
        raise HTTPException(403, "no")

    @app.get("/odd", operation_id="list_odd")
    async def odd() -> dict[str, Any]:
        return {"data": [1]}

    def client(org: str, prefix: str = "demo_") -> DemoClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        return DemoClient(http, org, prefix)

    return SimpleNamespace(app=app, client=client)  # type: ignore[return-value]


async def test_refused_and_odd_lists_are_gaps_not_errors() -> None:
    table = {
        "list_rows": {"meridian": 1},
        "list_plain": {"meridian": 2},
        "list_refused": {"meridian": 1},
        "list_odd": {"meridian": 1},
    }
    spec = [w for w in DEMO_WORKSPACES if w.key == "meridian"]
    from app.seed.coverage import report

    result = await report(_world(), table, spec)
    got = {g.operation_id: g for g in result.gaps}
    assert set(got) == {"list_refused", "list_odd"}
    assert "403" in got["list_refused"].note
    assert "items" in got["list_odd"].note
    assert result.checked == {"meridian": 4}
    assert result.empty == {"meridian": 2}
    assert [g.operation_id for g in await check(_world(), table)] == [
        "list_refused",
        "list_odd",
    ]
