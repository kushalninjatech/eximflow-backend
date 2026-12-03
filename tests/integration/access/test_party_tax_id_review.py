"""Party tax ids checked by the party's country pack (ADR 0119 §1): statuses on every read, 422 field
errors on invalid writes, and the backfill that flags old invalid ids without rejecting them."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.party import Party
from app.services.tax_id_review_service import recheck_tenant
from tests.access_support import DE_VAT, GSTIN
from tests.integration.access.conftest import API, if_match
from tests.integration.conftest import Workspace
from tests.packs.no_pack import country_without_a_pack

PARTIES = f"{API}/parties"
BAD_GSTIN = "27AAPFU0939F1ZX"  # right shape, wrong check character

pytestmark = pytest.mark.asyncio


def body(country: str, tax_ids: list[dict[str, str]], **kw: Any) -> dict[str, Any]:
    return {
        "legal_name": f"Synthetic Party {uuid.uuid4().hex[:6]}",
        "roles": ["customer"],
        "country": country,
        "tax_ids": tax_ids,
        **kw,
    }


async def legacy_party(ws: Workspace, country: str, tax_ids: list[dict[str, str]]) -> uuid.UUID:
    """A party stored before validation existed: written below the service on purpose."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        party = Party(
            tenant_id=ws.tenant_id,
            legal_name=f"Legacy Synthetic {uuid.uuid4().hex[:6]}",
            roles=["supplier"],
            country=country,
            tax_ids=tax_ids,
        )
        s.add(party)
        await s.flush()
        return party.id


async def test_statuses_follow_the_pack(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        PARTIES,
        json=body(
            "IN",
            [
                {"type": "gstin", "value": GSTIN.lower()},
                {"type": "PAN", "value": GSTIN[2:12]},
                {"type": "TAX", "value": "old-ref 1"},
            ],
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    ids = r.json()["tax_ids"]
    assert [(t["type"], t["status"], t["check"]) for t in ids] == [
        ("GSTIN", "verified", "check_digit"),
        ("PAN", "format_checked", "format"),
        ("TAX", "unverified", "none"),
    ]
    assert ids[2]["value"] == "OLDREF1"


async def test_a_country_without_a_pack_accepts_ids_unverified(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        PARTIES,
        json=body(country_without_a_pack(), [{"type": "TIN", "value": "12.345.678/0001-95"}]),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["tax_ids"][0] == {
        "type": "TIN",
        "value": "12345678000195",
        "status": "unverified",
        "check": "none",
        "name": None,
        "issue": None,
    }


async def test_invalid_ids_are_422_with_a_field_error_each(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        PARTIES,
        json=body(
            "IN",
            [
                {"type": "GSTIN", "value": GSTIN},
                {"type": "GSTIN", "value": BAD_GSTIN},
                {"type": "VAT", "value": DE_VAT},
            ],
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 422
    problem = r.json()
    assert problem["type"].endswith("/validation")
    assert problem["detail"] == "2 tax ids need attention."
    assert problem["details"]["code"] == "tax_id_invalid"
    assert [(e["loc"], e["type"]) for e in problem["errors"]] == [
        (["body", "tax_ids", 1, "value"], "tax_id.checksum"),
        (["body", "tax_ids", 2, "type"], "tax_id.type_unknown"),
    ]
    assert "check character" in problem["errors"][0]["msg"]


async def test_update_rechecks_ids_and_reports_fields(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = await client.post(
        PARTIES, json=body("DE", [{"type": "VAT", "value": DE_VAT}]), headers=ws.headers()
    )
    pid = created.json()["id"]
    r = await client.patch(
        f"{PARTIES}/{pid}",
        json={"tax_ids": [{"type": "VAT", "value": "DE987654321"}]},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 422
    assert r.json()["errors"][0]["loc"] == ["body", "tax_ids", 0, "value"]


async def test_old_invalid_ids_are_flagged_not_rejected(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    api_sessions: async_sessionmaker[AsyncSession],
    owner_engine: AsyncEngine,
) -> None:
    bad = await legacy_party(ws, "IN", [{"type": "GSTIN", "value": BAD_GSTIN}])
    good = await legacy_party(ws, "IN", [{"type": "GSTIN", "value": GSTIN}])
    elsewhere = await legacy_party(other_ws, "IN", [{"type": "GSTIN", "value": BAD_GSTIN}])

    # Read before any backfill: the pack's verdict is computed on every read.
    r = await client.get(f"{PARTIES}/{bad}", headers=ws.headers())
    assert r.status_code == 200
    flagged = r.json()["tax_ids"][0]
    assert flagged["status"] == "invalid"
    assert flagged["issue"]["severity"] == "error"
    assert flagged["issue"]["code"] == "tax_id.checksum"
    version = r.json()["version"]
    # Other fields can still change: an old id never blocks unrelated edits.
    r = await client.patch(
        f"{PARTIES}/{bad}", json={"notes": "Call before shipping"}, headers=if_match(ws.headers(), version)
    )  # fmt: skip
    assert r.status_code == 200, r.text
    version = r.json()["version"]

    listed = await client.get(PARTIES, params={"tax_id_status": "invalid"}, headers=ws.headers())
    assert bad not in {uuid.UUID(p["id"]) for p in listed.json()["items"]}  # not stored yet

    report = await recheck_tenant(ws.tenant_id, api_sessions, batch=1)
    assert report.flagged >= 1
    assert bad in report.flagged_ids
    assert good not in report.flagged_ids

    listed = await client.get(PARTIES, params={"tax_id_status": "invalid"}, headers=ws.headers())
    assert bad in {uuid.UUID(p["id"]) for p in listed.json()["items"]}
    verified = await client.get(PARTIES, params={"tax_id_status": "verified"}, headers=ws.headers())
    assert good in {uuid.UUID(p["id"]) for p in verified.json()["items"]}
    # The party's version, type and value are untouched; only the stored status changed.
    after = (await client.get(f"{PARTIES}/{bad}", headers=ws.headers())).json()
    assert after["version"] == version
    assert after["tax_ids"][0]["value"] == BAD_GSTIN

    # Audited and announced once; a second run changes nothing.
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        summaries = (
            (
                await conn.execute(
                    text("SELECT summary FROM audit_log WHERE subject_id = :p ORDER BY created_at"),
                    {"p": bad},
                )
            )
            .scalars()
            .all()
        )
        events = (
            await conn.execute(
                text("SELECT count(*) FROM domain_events WHERE type = 'party.tax_ids_flagged'")
            )
        ).scalar_one()
    assert "Tax ids flagged for review: GSTIN" in summaries
    assert events >= 1
    again = await recheck_tenant(ws.tenant_id, api_sessions)
    assert again.changed == 0

    # Tenant isolation: the other workspace's party wasn't touched by this tenant's recheck.
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(other_ws.tenant_id)}
        )
        stored = (
            await conn.execute(text("SELECT tax_ids FROM parties WHERE id = :p"), {"p": elsewhere})
        ).scalar_one()
    assert stored == [{"type": "GSTIN", "value": BAD_GSTIN}]
