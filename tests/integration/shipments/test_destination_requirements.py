"""Destination requirements through the API (#128, ADR 0285): references recorded against a
pattern, the checkpoint guard (manual moves refused, derived moves held at the blocked stage),
registrations from company registrations and party KYC files, statements printed on CI/PL,
rule packs holding the new kinds round-trip, tenant isolation, and migration 0357 round-tripping
with existing rows."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import clock
from app.core.config import Settings
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from app.models.party_kyc import PartyKycDocument
from app.models.shipment_requirement import ShipmentDocRequirement
from app.rules.requirements import RuleSpec
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    URL,
    add_booking,
    add_line,
    detail,
    make_party,
    make_shipment,
    milestone,
    transition,
)
from tests.integration.test_migrations import ROOT, _admin, _with_db

PACKS = "/api/v1/rule-packs"
PREVIEW = "/api/v1/documents/generate/preview"
ACID_VALUE = "1234567890123456789"

ACID: dict[str, Any] = {
    "rule_key": "eg.acid",
    "name": "EG: Advance Cargo Information (ACID) before shipment",
    "requirement_kind": "reference",
    "reference_label": "ACID",
    "reference_pattern": "^[0-9]{19}$",
    "side": "destination",
    "provider": "buyer",
    "needed_by_stage": "booking",
    "blocks_stage": "docs",
    "status": "to_verify",
    "verify": "ACID length and who obtains it (importer via Nafeza) - confirm with an EG broker",
    "source_citation": "https://www.nafeza.gov.eg/ (to verify)",
}
CI: dict[str, Any] = {
    "rule_key": "eg.ci",
    "name": "Commercial invoice",
    "document_type_code": "CI",
    "provider": "seller",
    "needed_by_stage": "docs",
}
GACC: dict[str, Any] = {
    "rule_key": "cn.gacc",
    "name": "CN: GACC overseas manufacturer registration",
    "requirement_kind": "registration",
    "registration_type": "GACC",
    "side": "destination",
    "provider": "seller",
    "needed_by_stage": "planning",
}
IMPORTER: dict[str, Any] = {
    "rule_key": "cn.importer",
    "name": "CN: importer licence of the buyer",
    "requirement_kind": "registration",
    "registration_type": "IMPORTER_LICENCE",
    "side": "destination",
    "provider": "buyer",
    "needed_by_stage": "planning",
}
STATEMENT = "No timber packaging or dunnage was used in this consignment."
ISPM: dict[str, Any] = {
    "rule_key": "au.packaging",
    "name": "AU: packaging declaration",
    "requirement_kind": "statement",
    "statement_text": STATEMENT,
    "statement_documents": ["CI", "PL"],
    "side": "destination",
    "provider": "seller",
    "needed_by_stage": "docs",
}


def if_match(ws: Workspace, version: int) -> dict[str, str]:
    return {**ws.headers(), "If-Match": f'W/"{version}"'}


async def publish_pack(
    client: httpx.AsyncClient,
    ws: Workspace,
    *rules: dict[str, Any],
    jurisdiction: str = "EG",
    code: str = "DEST-EG",
) -> dict[str, Any]:
    r = await client.post(
        PACKS,
        json={"code": code, "name": code, "jurisdiction": jurisdiction, "rules": list(rules)},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    pack = r.json()
    r = await client.post(f"{PACKS}/{pack['id']}/publish", headers=if_match(ws, pack["version"]))
    assert r.status_code == 200, r.text
    return dict(r.json())


async def requirements(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    r = await client.get(f"{URL}/{sid}/requirements", headers=ws.headers())
    assert r.status_code == 200, r.text
    return dict(r.json())


def row_of(req: dict[str, Any], code: str) -> dict[str, Any]:
    return dict(next(d for d in req["documents"] if d["document_type_code"] == code))


async def reference(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    value: str,
    code: str = "REF_ACID",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{URL}/{sid}/requirements/{code}/reference",
        json={"value": value},
        headers=headers or ws.headers(),
    )


async def eg_shipment(client: httpx.AsyncClient, ws: Workspace) -> str:
    await publish_pack(client, ws, CI, ACID)
    s = await make_shipment(client, ws, destination_country="EG", pod=None)
    return str(s["id"])


async def at_docs(client: httpx.AsyncClient, ws: Workspace, sid: str) -> None:
    """Cargo booked, documents in progress, the invoice waived: the checkpoint is `docs` and
    nothing but the ACID reference stands before customs."""
    await add_line(client, ws, sid)
    booking = await add_booking(client, ws, sid)
    r = await client.post(
        f"{URL}/{sid}/bookings/{booking['id']}/confirm",
        json={"booking_number": "SYN-DEST-1"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert (await transition(client, ws, sid, "documents", "in_progress")).status_code == 200
    w = await client.post(
        f"{URL}/{sid}/requirements/CI/waive",
        json={"reason": "Synthetic: invoice travels with the goods"},
        headers=ws.headers(),
    )
    assert w.status_code == 200, w.text
    assert (await detail(client, ws, sid))["stage"] == "docs"


# ---------------------------------------------------------------- AC2: references


async def test_ac2_a_reference_rule_opens_a_requirement_and_takes_a_matching_value(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    acid = row_of(await requirements(client, ws, sid), "REF_ACID")
    assert acid["requirement_kind"] == "reference"
    assert acid["status"] == "missing"
    assert (acid["reference_label"], acid["reference_pattern"]) == ("ACID", "^[0-9]{19}$")
    assert (acid["blocks_stage"], acid["holds_shipment"]) == ("docs", True)
    assert acid["name"] == ACID["name"]
    assert (acid["fact_status"], acid["fact_verify"]) == ("to_verify", ACID["verify"])
    assert acid["blocks_customs"] is False  # not a document: it holds through blocks_stage

    r = await reference(client, ws, sid, "1234")
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "reference_invalid"
    assert row_of(await requirements(client, ws, sid), "REF_ACID")["status"] == "missing"
    r = await reference(client, ws, sid, "   ")
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "reference_invalid"

    version = (await detail(client, ws, sid))["version"]
    r = await reference(client, ws, sid, f" {ACID_VALUE} ", headers=if_match(ws, version))
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == f'W/"{version + 1}"'
    acid = row_of(r.json(), "REF_ACID")
    assert (acid["status"], acid["reference_value"]) == ("received", ACID_VALUE)
    assert acid["reference_recorded_at"] is not None
    assert acid["holds_shipment"] is False
    # The same value again changes nothing (no new version).
    r = await reference(client, ws, sid, ACID_VALUE)
    assert r.status_code == 200
    assert r.headers["etag"] == f'W/"{version + 1}"'


async def test_reference_route_refusals(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    r = await reference(client, ws, sid, ACID_VALUE, code="CI")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "requirement_not_reference"
    assert (await reference(client, ws, sid, ACID_VALUE, code="REF_NOPE")).status_code == 404
    assert (await reference(client, ws, str(uuid.uuid4()), ACID_VALUE)).status_code == 404
    r = await reference(client, ws, sid, ACID_VALUE, headers=if_match(ws, 999))
    assert r.status_code == 412
    viewer = await ws.add_member(Role.VIEWER)
    assert (await reference(client, ws, sid, ACID_VALUE, headers=viewer)).status_code == 403
    assert (await reference(client, ws, sid, "x" * 121)).status_code == 422
    # Lower case codes are accepted like the sibling routes.
    assert (await reference(client, ws, sid, ACID_VALUE, code="ref_acid")).status_code == 200


# ---------------------------------------------------------------- AC3 + guard


async def test_ac3_a_manual_move_past_docs_is_refused_while_the_reference_is_open(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    await at_docs(client, ws, sid)
    r = await transition(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 409, r.text
    details = r.json()["details"]
    assert details["code"] == "destination_requirement_open"
    assert (details["stage"], details["requirements"]) == ("docs", ["REF_ACID"])
    assert ACID["name"] in r.json()["detail"]
    assert (await detail(client, ws, sid))["tracks"]["regulatory"]["state"] == "not_started"
    # Moves that don't take the checkpoint past docs still work.
    assert (await transition(client, ws, sid, "shipment", "on_hold", "Waiting")).status_code == 200
    assert (await transition(client, ws, sid, "shipment", "open")).status_code == 200

    assert (await reference(client, ws, sid, ACID_VALUE)).status_code == 200
    r = await transition(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 200, r.text
    assert (await detail(client, ws, sid))["stage"] == "customs"


async def test_a_waived_reference_no_longer_holds_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    await at_docs(client, ws, sid)
    r = await client.post(
        f"{URL}/{sid}/requirements/REF_ACID/waive",
        json={"reason": "The importer files ACID itself"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert row_of(r.json(), "REF_ACID")["holds_shipment"] is False
    assert (await transition(client, ws, sid, "regulatory", "filed")).status_code == 200


async def test_a_customs_fact_is_recorded_but_the_checkpoint_stays_at_docs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    await at_docs(client, ws, sid)
    # The write succeeds (derived moves are held back, never raised) ...
    await milestone(client, ws, sid, "CUSTOMS_CLEARED", T0 - timedelta(hours=2))
    s = await detail(client, ws, sid)
    assert s["stage"] == "docs"
    assert s["tracks"]["regulatory"]["state"] == "not_started"
    # ... and once the reference is recorded the facts move the shipment on.
    assert (await reference(client, ws, sid, ACID_VALUE)).status_code == 200
    s = await detail(client, ws, sid)
    assert s["tracks"]["regulatory"]["state"] == "cleared"
    assert s["stage"] == "customs"


# ---------------------------------------------------------------- AC4: registrations


async def test_ac4_a_registration_is_received_while_the_provider_holds_a_live_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await publish_pack(client, ws, GACC, IMPORTER, jurisdiction="CN", code="DEST-CN")
    buyer = await make_party(client, ws, name="Synthetic Import Co", country="CN")
    s = await make_shipment(client, ws, buyer, destination_country="CN", pod=None)
    sid = s["id"]
    req = await requirements(client, ws, sid)
    assert row_of(req, "REG_GACC")["provider"] == "us"
    assert row_of(req, "REG_IMPORTER_LICENCE")["provider"] == "buyer"
    assert row_of(req, "REG_GACC")["status"] == "missing"

    today = clock.now().date()
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        db.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                country="IN",
                type_code="GACC",
                number="SYN-GACC-OLD",
                valid_to=today - timedelta(days=1),
            )
        )
        db.add(
            PartyKycDocument(
                tenant_id=ws.tenant_id,
                party_id=uuid.UUID(buyer),
                kind="import_export_licence",
                title="Importer licence",
                expires_on=today - timedelta(days=1),
            )
        )
    req = await requirements(client, ws, sid)
    assert row_of(req, "REG_GACC")["status"] == "missing"  # expired: still open
    assert row_of(req, "REG_IMPORTER_LICENCE")["status"] == "missing"

    async with tenant_session(ctx, ws.sessions) as db:
        db.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                country="IN",
                type_code="gacc",
                number="SYN-GACC-NEW",
                valid_from=today - timedelta(days=30),
                valid_to=today + timedelta(days=365),
            )
        )
        db.add(
            PartyKycDocument(
                tenant_id=ws.tenant_id,
                party_id=uuid.UUID(buyer),
                kind="import_export_licence",
                title="Importer licence",
                expires_on=today + timedelta(days=30),
            )
        )
    req = await requirements(client, ws, sid)
    assert row_of(req, "REG_GACC")["status"] == "received"
    assert row_of(req, "REG_GACC")["registration_type"] == "GACC"
    assert row_of(req, "REG_IMPORTER_LICENCE")["status"] == "received"
    # The stored statuses follow on the next write.
    r = await client.post(f"{URL}/{sid}/requirements/refresh", headers=ws.headers())
    assert r.status_code == 200
    async with tenant_session(ctx, ws.sessions) as db:
        stored = {
            row.document_type_code: row.status
            for row in (
                await db.execute(
                    ShipmentDocRequirement.__table__.select().where(
                        ShipmentDocRequirement.shipment_id == uuid.UUID(sid)
                    )
                )
            ).all()
        }
    assert stored == {"REG_GACC": "received", "REG_IMPORTER_LICENCE": "received"}


async def test_a_registration_of_another_party_does_not_count(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await publish_pack(client, ws, IMPORTER, jurisdiction="CN", code="DEST-CN")
    buyer = await make_party(client, ws, name="Synthetic Import Co", country="CN")
    other = await make_party(client, ws, name="Another Buyer Ltd", country="CN")
    s = await make_shipment(client, ws, buyer, destination_country="CN", pod=None)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        db.add(
            PartyKycDocument(
                tenant_id=ws.tenant_id,
                party_id=uuid.UUID(other),
                kind="import_export_licence",
                title="Importer licence",
            )
        )
    req = await requirements(client, ws, s["id"])
    assert row_of(req, "REG_IMPORTER_LICENCE")["status"] == "missing"


# ---------------------------------------------------------------- AC5: statements


async def test_ac5_a_statement_prints_on_the_listed_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await publish_pack(client, ws, CI, ISPM, jurisdiction="AU", code="DEST-AU")
    s = await make_shipment(client, ws, destination_country="AU", pod=None)
    sid = s["id"]
    await add_line(client, ws, sid)
    statement = row_of(await requirements(client, ws, sid), "STMT_AU_PACKAGING")
    assert (statement["requirement_kind"], statement["status"]) == ("statement", "received")
    assert statement["statement_documents"] == ["CI", "PL"]
    for doc_type in ("CI", "PL"):
        r = await client.post(
            PREVIEW, json={"type": doc_type, "shipment_id": sid}, headers=ws.headers()
        )
        assert r.status_code == 200, r.text
        assert STATEMENT in r.text, doc_type
    # Waived: it no longer prints.
    r = await client.post(
        f"{URL}/{sid}/requirements/STMT_AU_PACKAGING/waive",
        json={"reason": "Buyer prints its own declaration"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    r = await client.post(PREVIEW, json={"type": "CI", "shipment_id": sid}, headers=ws.headers())
    assert STATEMENT not in r.text


# ---------------------------------------------------------------- AC1b: packs round-trip


def normal(rule: dict[str, Any]) -> dict[str, Any]:
    return RuleSpec.model_validate(rule).model_dump(mode="json")


async def test_ac1b_a_pack_with_every_new_kind_installs_rereads_and_drafts_unchanged(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dated = {**ACID, "effective_from": "2027-01-01", "effective_to": "2027-12-31"}
    verified = {**GACC, "status": "verified", "source_citation": "https://example.org/gacc"}
    rules = [CI, dated, verified, ISPM]
    expected = [normal(r) for r in rules]
    pack = await publish_pack(client, ws, *rules, jurisdiction="_global", code="DEST-ALL")
    assert pack["published"]["rules"] == expected

    r = await client.get(f"{PACKS}/{pack['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["published"]["rules"] == expected

    # A suggestion accepted into the pack copies the published rules into a new draft.
    r = await client.post(
        "/api/v1/rule-suggestions",
        json={
            "title": "Add the bill of lading",
            "rule_pack_id": pack["id"],
            "proposed_rule": {**CI, "rule_key": "eg.bl", "document_type_code": "BL"},
            "evidence": [{"kind": "manual", "ref": "syn", "summary": "Synthetic"}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/api/v1/rule-suggestions/{r.json()['id']}/accept", json={}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    r = await client.get(f"{PACKS}/{pack['id']}", headers=ws.headers())
    assert r.json()["draft"]["rules"][: len(expected)] == expected

    # Editing the draft with the same rules keeps them as they are.
    current = r.json()
    r = await client.put(
        f"{PACKS}/{pack['id']}",
        json={"name": current["name"], "jurisdiction": "_global", "rules": expected},
        headers=if_match(ws, current["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["rules"] == expected


async def test_pack_validation_of_the_new_kinds(client: httpx.AsyncClient, ws: Workspace) -> None:
    async def create(*rules: dict[str, Any]) -> httpx.Response:
        code = f"P-{uuid.uuid4().hex[:8]}"
        return await client.post(
            PACKS,
            json={"code": code, "name": "x", "jurisdiction": "EG", "rules": list(rules)},
            headers=ws.headers(),
        )

    r = await create({**ACID, "status": "verified", "source_citation": "Nafeza"})
    assert r.status_code == 422
    assert "https://" in r.text
    r = await create(ACID, {**ACID, "rule_key": "eg.acid.2", "reference_label": "AC-ID"})
    r2 = await create(
        {**ACID, "reference_label": "A-CID"},
        {**ACID, "rule_key": "eg.acid.2", "reference_label": "A CID"},
    )
    assert r.status_code == 201  # REF_ACID and REF_AC_ID: two references
    assert r2.status_code == 422
    assert "REF_A_CID" in r2.json()["detail"]
    r = await create({**ACID, "reference_pattern": "(a+)+$"})
    assert r.status_code == 422


# ---------------------------------------------------------------- AC7 through the API


async def test_ac7_a_rule_not_yet_in_force_on_the_etd_does_not_fire(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    etd = T0 + timedelta(days=20)
    later = {**ACID, "effective_from": (etd + timedelta(days=10)).date().isoformat()}
    await publish_pack(client, ws, CI, later)
    s = await make_shipment(client, ws, destination_country="EG", pod=None, etd=etd.isoformat())
    sid = s["id"]
    codes = {d["document_type_code"] for d in (await requirements(client, ws, sid))["documents"]}
    assert codes == {"CI"}
    # Moving the ETD into the rule's period brings it in.
    r = await client.patch(
        f"{URL}/{sid}",
        json={"etd": (etd + timedelta(days=15)).isoformat()},
        headers=if_match(ws, s["version"]),
    )
    assert r.status_code == 200, r.text
    codes = {d["document_type_code"] for d in (await requirements(client, ws, sid))["documents"]}
    assert codes == {"CI", "REF_ACID"}


# ---------------------------------------------------------------- AC8: tenant isolation


async def test_ac8_another_workspace_cannot_record_or_write_the_new_columns(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = await eg_shipment(client, ws)
    r = await reference(client, ws, sid, ACID_VALUE, headers=other_ws.headers())
    assert r.status_code == 404
    other = TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(other, other_ws.sessions) as db:
        result = await db.execute(
            update(ShipmentDocRequirement)
            .where(ShipmentDocRequirement.shipment_id == uuid.UUID(sid))
            .values(reference_value="9" * 19, blocks_stage=None)
        )
        assert result.rowcount == 0
    acid = row_of(await requirements(client, ws, sid), "REF_ACID")
    assert (acid["reference_value"], acid["blocks_stage"]) == (None, "docs")


# ---------------------------------------------------------------- AC8: migration 0357

PARENT = "0439"


@pytest.fixture(scope="module")
def mig_db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    """(alembic config as the owner, the superuser DSN: rows are inserted around RLS)."""
    name = f"mig0357_{uuid.uuid4().hex[:8]}"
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
    cfg.attributes["dsn"] = SecretStr(at(name, ("eximflow_owner", "eximflow_owner")))
    yield cfg, at(name)
    asyncio.run(_admin(at("postgres"), f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _rows_sync(dsn: str, sql: str) -> list[tuple[object, ...]]:
    return asyncio.run(_rows(dsn, sql))


def _seed(t: str, party: str, ship: str, pack: str, published: str, draft: str) -> list[str]:
    """A synthetic workspace with a published rule pack (one document rule), a draft and a
    shipment with one required document."""
    return [
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
        "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
        f"('{t}', 'syn-in', 'syn-in-{t[:8]}', 'active', 'it-1', 'IN', 'INR', 'UTC', "
        "'en', 4, ARRAY['trader'], '[]'::jsonb)",
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains, "
        "is_active, version) VALUES "
        f"('{party}', '{t}', 'Synthetic Buyer Ltd', ARRAY['customer'], 'EG', "
        "'[]'::jsonb, ARRAY[]::varchar[], true, 1)",
        "INSERT INTO shipments (id, tenant_id, ref, trade_direction, customer_id, mode, "
        "origin_country, destination_country, incoterm, payment_method, is_fcl, status, "
        "ops_state, documents_state, money_state, regulatory_state, phase, risk_level, "
        "risk_reasons, open_blocking_discrepancies, payment_overdue, version) VALUES "
        f"('{ship}', '{t}', 'SHP-SYN-357', 'export', '{party}', 'sea', 'IN', 'EG', "
        "'CIF', 'advance', true, 'open', 'planning', 'not_started', 'not_invoiced', "
        "'not_started', 'planning', 'on_track', '[]'::jsonb, 0, false, 1)",
        "INSERT INTO rule_packs (id, tenant_id, code, name, jurisdiction, status, origin, "
        "published_version_no, version) VALUES "
        f"('{pack}', '{t}', 'SYN-EG', 'Synthetic EG', 'EG', 'active', 'custom', 1, 1)",
        "INSERT INTO rule_pack_versions (id, tenant_id, rule_pack_id, version_no, status) "
        f"VALUES ('{published}', '{t}', '{pack}', 1, 'draft')",
        "INSERT INTO doc_requirement_rules (id, tenant_id, rule_pack_version_id, position, "
        "rule_key, name, document_type_code, side, conditions, provider, needed_by_stage, "
        "level, priority, is_active) VALUES "
        f"(gen_random_uuid(), '{t}', '{published}', 0, 'eg.ci', 'Invoice', 'CI', 'any', "
        "'{}'::jsonb, 'seller', 'docs', 'mandatory', 100, true)",
        f"UPDATE rule_pack_versions SET status = 'published', published_at = now() "
        f"WHERE id = '{published}'",
        "INSERT INTO rule_pack_versions (id, tenant_id, rule_pack_id, version_no, status) "
        f"VALUES ('{draft}', '{t}', '{pack}', 2, 'draft')",
        "INSERT INTO shipment_doc_requirements (id, tenant_id, shipment_id, document_type_code, "
        "name, provider, needed_by_stage, level, reasons, notes, sources, depends_on, "
        "rules_source, is_required, status, computed_at) VALUES "
        f"(gen_random_uuid(), '{t}', '{ship}', 'CI', 'Commercial invoice', 'us', 'docs', "
        "'mandatory', '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, 'tenant', true, "
        "'missing', now())",
    ]


def test_ac8_migration_0357_round_trips_with_existing_rows(mig_db: tuple[Config, str]) -> None:
    cfg, dsn = mig_db
    t, party, ship, pack, published, draft = (str(uuid.uuid4()) for _ in range(6))
    command.upgrade(cfg, PARENT)
    asyncio.run(_admin(dsn, *_seed(t, party, ship, pack, published, draft)))

    command.upgrade(cfg, "0357")
    # Existing rules and rows are documents, with the defaults.
    assert _rows_sync(
        dsn,
        "SELECT requirement_kind, statement_documents::text, fact_status, document_type_code "
        "FROM doc_requirement_rules",
    ) == [("document", "[]", None, "CI")]
    assert _rows_sync(
        dsn,
        "SELECT requirement_kind, reference_value, blocks_stage FROM shipment_doc_requirements",
    ) == [("document", None, None)]
    assert _rows_sync(
        dsn,
        "SELECT table_name, is_nullable FROM information_schema.columns "
        "WHERE column_name = 'document_type_code' AND table_name IN "
        "('doc_requirement_rules', 'shipment_doc_requirements') ORDER BY 1",
    ) == [("doc_requirement_rules", "YES"), ("shipment_doc_requirements", "NO")]
    # A reference rule needs no document type; a document rule still does.
    asyncio.run(
        _admin(
            dsn,
            "INSERT INTO doc_requirement_rules (id, tenant_id, rule_pack_version_id, position, "
            "rule_key, name, side, conditions, provider, needed_by_stage, level, priority, "
            "is_active, requirement_kind, reference_label, blocks_stage) VALUES "
            f"(gen_random_uuid(), '{t}', '{draft}', 0, 'eg.acid', 'ACID', 'destination', "
            "'{}'::jsonb, 'buyer', 'booking', 'mandatory', 100, true, 'reference', "
            "'ACID no.', 'docs')",
            "INSERT INTO shipment_doc_requirements (id, tenant_id, shipment_id, "
            "document_type_code, name, provider, needed_by_stage, level, reasons, notes, "
            "sources, depends_on, rules_source, is_required, status, computed_at, "
            "requirement_kind, reference_value, blocks_stage) VALUES "
            f"(gen_random_uuid(), '{t}', '{ship}', 'REF_ACID_NO_', 'ACID', 'buyer', 'booking', "
            "'mandatory', '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, 'tenant', true, "
            f"'received', now(), 'reference', '{ACID_VALUE}', 'docs')",
        )
    )
    bad = (
        "INSERT INTO doc_requirement_rules (id, tenant_id, rule_pack_version_id, position, "
        "rule_key, name, side, conditions, provider, needed_by_stage, level, priority, "
        f"is_active) VALUES (gen_random_uuid(), '{t}', '{draft}', 1, 'eg.x', 'x', 'any', "
        "'{}'::jsonb, 'seller', 'docs', 'mandatory', 100, true)"
    )
    with pytest.raises(IntegrityError):
        asyncio.run(_admin(dsn, bad))
    for column, value in (("requirement_kind", "'permit'"), ("blocks_stage", "'ready_to_ship'")):
        with pytest.raises(IntegrityError):
            asyncio.run(_admin(dsn, f"UPDATE shipment_doc_requirements SET {column} = {value}"))
    # Forced RLS on both tables is untouched.
    assert _rows_sync(
        dsn,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname IN "
        "('doc_requirement_rules', 'shipment_doc_requirements') ORDER BY 1",
    ) == [("doc_requirement_rules", True, True), ("shipment_doc_requirements", True, True)]

    command.downgrade(cfg, PARENT)
    # Rows stay: the reference rule is switched off under its derived code, the reference row
    # is no longer required, and NOT NULL is back.
    assert _rows_sync(
        dsn,
        "SELECT rule_key, document_type_code, is_active FROM doc_requirement_rules ORDER BY 1",
    ) == [("eg.acid", "REF_ACID_NO_", False), ("eg.ci", "CI", True)]
    assert _rows_sync(
        dsn,
        "SELECT document_type_code, is_required FROM shipment_doc_requirements ORDER BY 1",
    ) == [("CI", True), ("REF_ACID_NO_", False)]
    assert _rows_sync(
        dsn,
        "SELECT is_nullable FROM information_schema.columns WHERE column_name = "
        "'document_type_code' AND table_name = 'doc_requirement_rules'",
    ) == [("NO",)]
    assert _rows_sync(
        dsn,
        "SELECT count(*) FROM information_schema.columns WHERE column_name IN "
        "('requirement_kind', 'reference_value', 'fact_verify') AND table_name IN "
        "('doc_requirement_rules', 'shipment_doc_requirements')",
    ) == [(0,)]
    # The published version is still frozen.
    with pytest.raises(IntegrityError):
        asyncio.run(_admin(dsn, "DELETE FROM doc_requirement_rules WHERE rule_key = 'eg.ci'"))

    command.upgrade(cfg, "head")
    assert _rows_sync(
        dsn, "SELECT requirement_kind FROM doc_requirement_rules ORDER BY rule_key"
    ) == [("document",), ("document",)]


# ---------------------------------------------------------------- review round


async def test_only_documents_count_in_the_documents_summaries(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The shipment header and the operations dashboard count documents only: a reference, a
    registration or a statement never keeps them below 100% or 'awaited'. An open reference with
    a due date is still a deadline; once recorded it is not."""
    await publish_pack(client, ws, CI, ACID, ISPM)
    sid = str((await make_shipment(client, ws, destination_country="EG", pod=None))["id"])
    rows = (await requirements(client, ws, sid))["documents"]
    codes = {d["document_type_code"]: d["requirement_kind"] for d in rows}
    assert (codes["REF_ACID"], codes["STMT_AU_PACKAGING"]) == ("reference", "statement")
    documents = [c for c, kind in codes.items() if kind == "document"]
    assert "CI" in documents
    for code in documents:
        r = await client.post(
            f"{URL}/{sid}/requirements/{code}/waive",
            json={"reason": "Synthetic: not needed"},
            headers=ws.headers(),
        )
        assert r.status_code == 200, r.text
    r = await client.patch(
        f"{URL}/{sid}/requirements/REF_ACID",
        json={"due_at": (clock.now() - timedelta(days=1)).isoformat()},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"{URL}/{sid}/summary", headers=ws.headers())
    assert r.status_code == 200, r.text
    summary = r.json()["documents"]
    assert (summary["required"], summary["waived"]) == (len(documents), len(documents))
    assert (summary["missing"], summary["received"], summary["percent_complete"]) == (0, 0, 100)
    assert summary["overdue"] == 0
    due = [d for d in r.json()["next_deadlines"] if d["ref"] == "REF_ACID"]
    assert [d["overdue"] for d in due] == [True]

    r = await client.get("/api/v1/operations/summary", headers=ws.headers())
    assert r.status_code == 200, r.text
    ops = r.json()["documents"]
    assert (ops["ready"], ops["in_review"], ops["awaited"]) == (len(documents), 0, 0)

    assert (await reference(client, ws, sid, ACID_VALUE)).status_code == 200
    r = await client.get(f"{URL}/{sid}/summary", headers=ws.headers())
    assert [d for d in r.json()["next_deadlines"] if d["ref"] == "REF_ACID"] == []


async def test_a_reference_on_another_kind_is_refused_before_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Status before version: a retry with an old ETag still gets the meaningful 409."""
    sid = await eg_shipment(client, ws)
    assert row_of(await requirements(client, ws, sid), "CI")["requirement_kind"] == "document"
    r = await reference(client, ws, sid, ACID_VALUE, code="CI", headers=if_match(ws, 999))
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "requirement_not_reference"
    # A reference requirement with an old ETag is still a version conflict.
    r = await reference(client, ws, sid, ACID_VALUE, headers=if_match(ws, 999))
    assert r.status_code == 412
