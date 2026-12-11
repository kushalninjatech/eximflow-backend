"""Saved views and view preferences accept the igst-check and commissions pages (ticket #1029)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.constants import Role
from app.core.shipment_constants import ViewPage
from tests.integration.conftest import Workspace
from tests.integration.test_migrations import ROOT, _admin, _with_db

SAVED = "/api/v1/saved-views"
ME = "/api/v1/me/view-preferences"
TEAM = "/api/v1/view-preferences"
REVISION = "0903"
PAGES = ("igst-check", "commissions")
PAGE_BODY = {"filters": {}, "layout": "list", "group_by": None, "show_empty": False}


def _view(page: str, name: str = "Open for me", scope: str = "user") -> dict[str, object]:
    return {
        "page": page,
        "name": name,
        "scope": scope,
        "filters": {"f": ["status:open"]},
        "layout": "list",
        "group_by": None,
        "show_empty": False,
    }


TEAM_BODY = {"filters": {}, "layout": "board", "group_by": "status", "show_empty": True}
by_page = pytest.mark.parametrize("page", PAGES)


@by_page
async def test_ac1_create_list_update_view(
    client: httpx.AsyncClient, ws: Workspace, page: str
) -> None:
    ops = await ws.add_member(Role.OPS)
    r = await client.post(SAVED, json=_view(page), headers=ops)
    assert r.status_code == 201, r.text
    assert r.json()["page"] == page
    listed = await client.get(SAVED, params={"page": page}, headers=ops)
    assert listed.status_code == 200, listed.text
    assert [v["id"] for v in listed.json()] == [r.json()["id"]]
    assert (await client.get(SAVED, params={"page": "shipments"}, headers=ops)).json() == []
    etag = r.headers["etag"]
    u = await client.patch(
        f"{SAVED}/{r.json()['id']}", json={"name": "Renamed"}, headers={**ops, "If-Match": etag}
    )
    assert u.status_code == 200, u.text
    assert (u.json()["name"], u.json()["page"]) == ("Renamed", page)


@by_page
async def test_ac2_preferences_personal_and_team(
    client: httpx.AsyncClient, ws: Workspace, page: str
) -> None:
    ops = await ws.add_member(Role.OPS)
    r = await client.put(f"{ME}/{page}", json=PAGE_BODY, headers=ops)
    assert r.status_code == 200, r.text
    assert (r.json()["page"], r.json()["source"]) == (page, "user")
    assert (await client.get(f"{ME}/{page}", headers=ops)).json()["page"] == page
    r = await client.put(f"{TEAM}/{page}/team", json=TEAM_BODY, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert (r.json()["layout"], r.json()["source"]) == ("board", "team")


async def test_ac3_unknown_page_stays_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    def bad_page(r: httpx.Response) -> bool:
        return r.status_code == 422 and any(e["loc"][-1] == "page" for e in r.json()["errors"])

    assert bad_page(await client.put(f"{ME}/returnz", json=PAGE_BODY, headers=ws.headers()))
    r = await client.post(SAVED, json={"page": "igst_check", "name": "x"}, headers=ws.headers())
    assert bad_page(r), r.text
    assert bad_page(await client.get(SAVED, params={"page": "commission"}, headers=ws.headers()))


async def test_ac4_old_pages_still_accepted_and_openapi(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = [
        "shipments",
        "orders",
        "report:order-book",
        "vendor-bills",
        "voice-notes",
        "cases",
        "returns",
        "job-work",
    ]
    assert {p.value for p in ViewPage} >= {*old, *PAGES}
    for page in old:
        r = await client.put(f"{ME}/{page}", json=PAGE_BODY, headers=ws.headers())
        assert r.status_code == 200, (page, r.text)
    spec = (await client.get("/openapi.json")).json()
    assert set(PAGES) <= set(spec["components"]["schemas"]["ViewPage"]["enum"])


@by_page
async def test_ac5_tenant_isolation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, page: str
) -> None:
    r = await client.post(SAVED, json=_view(page, "Team", "team"), headers=ws.headers())
    assert r.status_code == 201, r.text
    view_id = r.json()["id"]
    theirs = await client.get(SAVED, params={"page": page}, headers=other_ws.headers())
    assert (theirs.status_code, theirs.json()) == (200, [])
    got = await client.get(f"{SAVED}/{view_id}", headers=other_ws.headers())
    assert got.status_code == 404, got.text
    ops = await ws.add_member(Role.OPS)
    assert (await client.post(SAVED, json=_view(page, "T", "team"), headers=ops)).status_code == 403
    r = await client.put(f"{TEAM}/{page}/team", json=TEAM_BODY, headers=ops)
    assert r.status_code == 403, r.text
    assert (await client.get(SAVED, params={"page": page})).status_code == 401


# ---------------------------------------------------------------- migration (AC6)


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str, str]]:
    name = f"mig0903_{uuid.uuid4().hex[:8]}"
    dsn = stack_settings.postgres_migrate_dsn
    superuser = ("postgres", "postgres")  # the container's superuser (synthetic test stack)

    def at(database: str, role: tuple[str, str] = superuser) -> str:
        return _with_db(dsn, user=role[0], password=role[1], database=database)

    asyncio.run(_admin(at("postgres"), f"CREATE DATABASE {name} OWNER eximflow_owner"))
    asyncio.run(
        _admin(
            at(name),
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    owner = at(name, ("eximflow_owner", "eximflow_owner"))
    cfg.attributes["dsn"] = SecretStr(owner)
    yield cfg, owner, at(name)
    asyncio.run(_admin(at("postgres"), f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _checks(dsn: str) -> dict[str, str]:
    rows = asyncio.run(
        _rows(
            dsn,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname IN ('ck_saved_views_page_valid', 'ck_view_preferences_page_valid')",
        )
    )
    return {str(n): str(d) for n, d in rows}


def test_ac6_migration_round_trip_keeps_other_rows(db: tuple[Config, str, str]) -> None:
    cfg, owner, superuser = db
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1
    previous = script.get_revision(REVISION).down_revision
    assert isinstance(previous, str)
    command.upgrade(cfg, previous)
    before = _checks(owner)
    assert "'shipments'" in before["ck_saved_views_page_valid"]
    assert all(f"'{p}'" not in before["ck_saved_views_page_valid"] for p in PAGES)

    tenant = "00000000-0000-0000-0000-0000000009a3"
    asyncio.run(
        _admin(
            superuser,
            "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
            "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
            f"('{tenant}', 'syn', 'syn', 'active', 'it-1', 'IN', "
            "'USD', 'UTC', 'en', 1, ARRAY['exporter'], '[]'::jsonb)",
            "INSERT INTO saved_views (id, tenant_id, page, name, scope, layout, filters, "
            f"show_empty, version) VALUES (gen_random_uuid(), '{tenant}', "
            "'shipments', 'old', 'team', 'list', '{}'::jsonb, false, 1)",
            "INSERT INTO view_preferences (id, tenant_id, page, layout, filters, show_empty, "
            f"user_id) VALUES (gen_random_uuid(), '{tenant}', "
            "'orders', 'list', '{}'::jsonb, false, NULL)",
        )
    )
    command.upgrade(cfg, REVISION)
    after = _checks(owner)
    for table in ("saved_views", "view_preferences"):
        definition = after[f"ck_{table}_page_valid"]
        for page in ("shipments", "orders", "report:order-book", "vendor-bills", "cases", *PAGES):
            assert f"'{page}'" in definition
    asyncio.run(
        _admin(
            superuser,
            "INSERT INTO saved_views (id, tenant_id, page, name, scope, layout, filters, "
            f"show_empty, version) VALUES (gen_random_uuid(), '{tenant}', "
            "'igst-check', 'new', 'team', 'list', '{}'::jsonb, false, 1)",
            "INSERT INTO view_preferences (id, tenant_id, page, layout, filters, show_empty, "
            f"user_id) VALUES (gen_random_uuid(), '{tenant}', "
            "'commissions', 'list', '{}'::jsonb, false, NULL)",
        )
    )

    command.downgrade(cfg, previous)
    assert _checks(owner) == before
    assert asyncio.run(_rows(superuser, "SELECT page FROM saved_views")) == [("shipments",)]
    assert asyncio.run(_rows(superuser, "SELECT page FROM view_preferences")) == [("orders",)]
    forced = asyncio.run(
        _rows(
            owner,
            "SELECT relname, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('saved_views', 'view_preferences') ORDER BY relname",
        )
    )
    assert forced == [("saved_views", True), ("view_preferences", True)]
    command.upgrade(cfg, "head")
