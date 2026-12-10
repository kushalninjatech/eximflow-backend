"""#242 the three more demo workspaces: Harbourline (HK), Lakeshore (US) and Gulfgate (AE) get
their facts, people, parties, products, orders and shipments through the real API, are isolated
from the other workspaces, and a re-run creates nothing."""

from __future__ import annotations

from typing import Any

import pytest

from app.repositories.activity import EventRepository
from app.seed.demo import DemoClient, DemoReport, DemoWorld, seed_demo
from app.seed.demo_ae import GULFGATE, GulfgateSeeder
from app.seed.demo_data import DEMO_ORG, EU_ORG
from app.seed.demo_hk import HARBOURLINE, HarbourlineSeeder, SmallWorkspace
from app.seed.demo_us import LAKESHORE, LakeshoreSeeder
from app.seed.modules.work_ai import SCREENING_PARTIES

SPECS: dict[str, SmallWorkspace] = {s.key: s for s in (HARBOURLINE, LAKESHORE, GULFGATE)}
FACTS = {
    "harbourline": ("HK", "HKD", "Asia/Hong_Kong", ["trader"], 4),
    "lakeshore": ("US", "USD", "America/Chicago", ["importer"], 1),
    "gulfgate": ("AE", "AED", "Asia/Dubai", ["exporter", "importer"], 1),
}

# What the seed modules add on top of the core records: work_ai screens two synthetic parties in
# the exporter workspaces (Harbourline and Gulfgate here) and buying_stock raises two import
# purchase orders at Lakeshore (#263-#272 on top of #242).
MODULE_PARTIES: dict[str, set[str]] = {
    "harbourline": set(SCREENING_PARTIES),
    "gulfgate": set(SCREENING_PARTIES),
}
MODULE_ORDERS: dict[str, int] = {"lakeshore": 2}


def client(world: DemoWorld, key: str) -> DemoClient:
    return world.client(SPECS[key].org, SPECS[key].prefix)


async def orders_of(api: DemoClient, spec: SmallWorkspace) -> list[dict[str, Any]]:
    url = "orders/purchase-orders" if spec.direction == "import" else "orders/sales-orders"
    return list((await api.get(url, limit=200))["items"])


@pytest.mark.parametrize("key", ["harbourline", "lakeshore", "gulfgate"])
async def test_ac1_workspace_facts(demo: list[DemoReport], demo_world: DemoWorld, key: str) -> None:
    spec = SPECS[key]
    api = client(demo_world, key)
    ws = await api.get("workspace")
    country, currency, tz, roles, fy = FACTS[key]
    assert ws["name"] == spec.name
    assert (ws["country"], ws["base_currency"], ws["timezone"]) == (country, currency, tz)
    assert sorted(ws["trade_roles"]) == sorted(roles)
    assert ws["fiscal_year_start_month"] == fy
    members = await api.get("workspace/members")
    assert sorted(m["role"] for m in members) == ["finance", "operations", "owner"]
    for person in spec.people:
        assert (await api.get("me", user=person.key))["role"] == person.role.value


async def test_ac2_minimum_records(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    for key, spec in SPECS.items():
        api = client(demo_world, key)
        parties = (await api.get("parties", limit=200))["items"]
        names = {p["legal_name"] for p in parties}
        assert len(parties) == len(names), key
        assert names == {p.name for p in spec.parties} | MODULE_PARTIES.get(key, set()), key
        roles = {r for p in parties for r in p["roles"]}
        assert {"supplier", "customer", "shipping_line", "bank"} <= roles, key
        assert {"freight_forwarder", "customs_broker"} <= roles, key
        assert len((await api.get("products", limit=200))["items"]) == 6, key
        assert len(await orders_of(api, spec)) == len(spec.orders) + MODULE_ORDERS.get(key, 0), key
        ships = (await api.get("shipments", limit=200))["items"]
        assert len(ships) == 3, key
        by_stage = {s["tracks"]["ops"]["state"] for s in ships}
        assert by_stage == {"planning", "sailed", "arrived"}, (key, by_stage)


async def test_ac3_trade_shapes(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    hk = client(demo_world, "harbourline")
    rows = (await hk.get("shipments", limit=50))["items"]
    full = [await hk.get(f"shipments/{r['id']}") for r in rows]
    trans = [s for s in full if s["trade_flow"] == "transshipment"]
    direct = [s for s in full if s["trade_flow"] == "merchant" and s["pol"] == "CNYTN"]
    assert len(trans) == 1
    assert "HKHKG" in trans[0]["notes"]
    assert (trans[0]["origin_country"], trans[0]["destination_country"]) == ("VN", "DE")
    assert any(s["origin_country"] == "CN" and s["destination_country"] == "US" for s in direct)
    assert {s["trade_direction"] for s in full} == {"export"}
    us = client(demo_world, "lakeshore")
    imports = (await us.get("shipments", limit=50))["items"]
    assert len(imports) == 3
    assert {s["trade_direction"] for s in imports} == {"import"}
    ae = client(demo_world, "gulfgate")
    exports = [
        await ae.get(f"shipments/{r['id']}") for r in (await ae.get("shipments", limit=50))["items"]
    ]
    assert {s["destination_country"] for s in exports} == {"SA", "KE"}
    assert {s["trade_flow"] for s in exports} == {"re_export"}


async def test_ac4_isolation(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    keys = list(SPECS)
    clients = {k: client(demo_world, k) for k in keys}
    clients["meridian"] = demo_world.client(DEMO_ORG)
    clients["nordhafen"] = demo_world.client(EU_ORG, "demo_eu_")
    ids: dict[str, set[str]] = {}
    for name, api in clients.items():
        ids[name] = {s["id"] for s in (await api.get("shipments", limit=200))["items"]}
    names = list(clients)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            assert not ids[a] & ids[b], (a, b)
    # A record of one workspace is a 404 in another, and a user of one is a 403 in another.
    some = next(iter(ids["harbourline"]))
    for other in ("lakeshore", "gulfgate", "meridian", "nordhafen"):
        r = await clients[other].http.get(
            f"/api/v1/shipments/{some}", headers=clients[other].headers()
        )
        assert r.status_code == 404, other
    intruder = {"Authorization": f"Bearer fake:{LAKESHORE.org}:{HARBOURLINE.prefix}owner"}
    assert (
        await clients["lakeshore"].http.get("/api/v1/shipments", headers=intruder)
    ).status_code == 403
    # Lakeshore's Indian supplier has Meridian's and Nordhafen's name, as its own record.
    ours = (await clients["lakeshore"].get("parties", q="Gujarat Solvents"))["items"]
    theirs = (await clients["nordhafen"].get("parties", q="Gujarat Solvents"))["items"]
    assert len(ours) == len(theirs) == 1
    assert ours[0]["id"] != theirs[0]["id"]


async def _events(world: DemoWorld, key: str) -> int:
    from sqlalchemy import text

    from app.core.constants import ActorType
    from app.core.tenancy import TenantContext
    from app.db.session import tenant_session
    from app.seed.modules.workspaces import tenant_id_for_org

    ctx = TenantContext(
        tenant_id=await tenant_id_for_org(world.sessions, SPECS[key].org),
        actor_type=ActorType.SYSTEM,
    )
    async with tenant_session(ctx, world.sessions) as s:
        return int(
            (
                await s.execute(
                    text("SELECT count(*) FROM domain_events WHERE type = 'demo.seeded'")
                )
            ).scalar_one()
        )


async def test_ac5_rerun_and_resume(
    demo: list[DemoReport], demo_world: DemoWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    from app.core.constants import ActorType
    from app.core.tenancy import TenantContext
    from app.db.session import tenant_session
    from app.seed.modules.workspaces import tenant_id_for_org

    again = await seed_demo(demo_world.sessions, world=demo_world)
    assert all(r.already_seeded for r in again)

    async def snapshot(key: str) -> tuple[int, ...]:
        api = client(demo_world, key)
        try:
            ships = (await api.get("shipments", limit=200))["items"]
            lines = [len(await api.get(f"shipments/{s['id']}/lines")) for s in ships]
            return (
                len((await api.get("parties", limit=200))["items"]),
                len((await api.get("products", limit=200))["items"]),
                len(await orders_of(api, SPECS[key])),
                len(ships),
                *sorted(lines),
            )
        finally:
            await api.http.aclose()

    before = {k: await snapshot(k) for k in SPECS}
    events = {k: await _events(demo_world, k) for k in SPECS}
    assert set(events.values()) == {1}

    # Build the half-finished state a crash leaves: the order shipments of Harbourline and
    # Gulfgate exist but lost their tag (crash between create and tag), and Lakeshore's last
    # import shipment has no line (crash between create and add-line).
    for key in ("harbourline", "gulfgate"):
        api = client(demo_world, key)
        try:
            for row in (await api.get("shipments", limit=200))["items"]:
                full = await api.get(f"shipments/{row['id']}")
                await api.patch(f"shipments/{row['id']}", {"notes": "crash"}, full["version"])
        finally:
            await api.http.aclose()
    ctx = TenantContext(
        tenant_id=await tenant_id_for_org(demo_world.sessions, LAKESHORE.org),
        actor_type=ActorType.SYSTEM,
    )
    async with tenant_session(ctx, demo_world.sessions) as s:
        await s.execute(text("DELETE FROM shipment_lines"))
    partial = await snapshot("lakeshore")
    assert partial != before["lakeshore"]

    # Run the seeders as if the completion mark had not been written, without writing a second.
    async def unseeded(self: Any, type: str) -> bool:
        return False

    real_append = EventRepository.append

    async def append(self: Any, ctx: Any, **kw: Any) -> Any:
        if kw.get("type") == "demo.seeded":
            return None
        return await real_append(self, ctx, **kw)

    monkeypatch.setattr(EventRepository, "exists_of_type", unseeded)
    monkeypatch.setattr(EventRepository, "append", append)
    for seeder in (HarbourlineSeeder, LakeshoreSeeder, GulfgateSeeder):
        report = await seeder(demo_world).run()
        assert report.counts == {}, (seeder.__name__, report.counts)
    assert {k: await snapshot(k) for k in SPECS} == before
    assert {k: await _events(demo_world, k) for k in SPECS} == events
