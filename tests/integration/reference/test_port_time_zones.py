"""Port time zones against real Postgres: stored by the seed, stable on reload, served by the API."""

from __future__ import annotations

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories.reference import UpsertResult
from app.seed.reference import load_reference


async def test_ac1_ac3_seed_stores_zones_and_a_reload_changes_nothing(
    first_load: dict[str, UpsertResult], owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with owner_sessions() as s:
        rows = (
            await s.execute(
                text("SELECT unlocode, time_zone FROM ports WHERE unlocode IN ('USLAX','INNSA')")
            )
        ).all()
        missing = (
            await s.execute(
                text("SELECT count(*) FROM ports WHERE latitude IS NOT NULL AND time_zone IS NULL")
            )
        ).scalar_one()
    assert dict(rows) == {"USLAX": "America/Los_Angeles", "INNSA": "Asia/Kolkata"}
    assert missing == 0
    async with owner_sessions() as s, s.begin():
        report = await load_reference(s)
    assert report["ports"].inserted == 0
    assert report["ports"].updated == 0


async def test_ac5_port_responses_include_time_zone(ref_client: httpx.AsyncClient) -> None:
    one = await ref_client.get("/api/v1/reference/ports/USLAX")
    assert one.status_code == 200
    assert one.json()["time_zone"] == "America/Los_Angeles"
    listed = await ref_client.get("/api/v1/reference/ports", params={"q": "Los Angeles"})
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert items
    assert all("time_zone" in p for p in items)
    by_code = {p["unlocode"]: p for p in items}
    assert by_code["USLAX"]["time_zone"] == "America/Los_Angeles"
