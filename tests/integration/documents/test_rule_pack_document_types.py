"""Every document a starter rule pack requires is a document type a person can upload and a
generated or received document can satisfy (migration 0065). Before it, SDS, REACH_CONF, ENS, ISF
and nine more codes were required by the packs but unknown to the registry, so the requirement
could never be met (found by the core v1 acceptance test, step 7)."""

from __future__ import annotations

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.rules_constants import RequirementKind
from app.rules.starter import starter_packs
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import uploaded
from tests.synthetic_documents import pdf


def required_codes() -> set[str]:
    codes: set[str] = set()
    for pack in starter_packs():
        # Reference, registration and statement rules (#128) name no document type.
        codes |= {
            r.document_type_code
            for r in pack.rules
            if r.requirement_kind is RequirementKind.DOCUMENT and r.document_type_code
        }
        for dep in pack.dependencies:
            codes |= {dep.document_type_code, dep.depends_on_type_code}
    return codes


async def test_every_document_a_starter_pack_requires_is_a_known_type(
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.connect() as conn:
        known = set(
            (await conn.execute(text("SELECT code FROM document_types WHERE is_active"))).scalars()
        )
    assert required_codes() - known == set()


async def test_documents_of_the_rule_pack_types_upload_and_are_listed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for code in ("SDS", "REACH_CONF", "ENS", "ISF"):
        doc = await uploaded(client, ws, pdf([[code]]), document_type_code=code)
        assert doc["document_type_code"] == code
    types = await client.get("/api/v1/document-types", headers=ws.headers())
    assert types.status_code == 200, types.text
    listed = {t["code"]: t for t in types.json()}
    assert listed["SDS"]["name"] == "Safety data sheet"
    assert listed["ENS"]["category"] == "customs"
