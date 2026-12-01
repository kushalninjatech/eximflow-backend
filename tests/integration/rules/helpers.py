"""Shared bodies for the rules/checks/LC integration tests."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from tests.integration.conftest import Workspace
from tests.rules.samples import MT700_FULL

TABLES = (
    "rule_packs",
    "rule_pack_versions",
    "doc_requirement_rules",
    "document_dependencies",
    "rule_suggestions",
    "letters_of_credit",
    "lc_required_documents",
    "lc_conditions",
    "lc_amendments",
    "check_rules",
    "check_runs",
    "discrepancies",
)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def if_match(ws: Workspace, version: int) -> dict[str, str]:
    return {**ws.headers(), "If-Match": f'W/"{version}"'}


def rule(key: str, code: str, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "rule_key": key,
        "name": f"Rule {key}",
        "document_type_code": code,
        "provider": "seller",
        "needed_by_stage": "docs",
    }
    body.update(kw)
    return body


def custom_pack(code: str = "TENANT-SORTEX", **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "code": code,
        "name": "Buyer-specific: sortex report on cumin",
        "jurisdiction": "_global",
        "rules": [
            rule(
                "tenant.sortex",
                "SORTEX",
                provider="supplier",
                conditions={"hs_prefixes": ["0909"], "destination_countries": ["AE"]},
                source_citation="Buyer instruction (synthetic)",
            )
        ],
        "dependencies": [],
    }
    body.update(kw)
    return body


FACTS: dict[str, Any] = {
    "origin_country": "IN",
    "destination_country": "AE",
    "transport_mode": "sea",
    "incoterm": "CFR",
    "payment_method": "lc_sight",
    "hs_codes": ["0909.31"],
    "product_flags": ["plant_origin", "food"],
}


def matrix(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "consignee.text": {"MASTER": "Busan Textile Co., Ltd.", "BL_DRAFT": "BUSAN TEXTILE CO LTD"},
        "notify.text": {"MASTER": "Hanbit Customs Co., Ltd."},
        "goods.hs_code": {"MASTER": "52052310", "CI": "5205.23", "BL_DRAFT": "5205.24"},
        "goods.gross_weight_kg": {"MASTER": "12500", "PL": "12,500.00 KGS", "BL_DRAFT": "12500"},
        "invoice.amount": {"CI": "118,500.00"},
        "invoice.currency": {"MASTER": "USD", "CI": "USD"},
        "transport.shipped_on_board_date": {"BL_DRAFT": "2026-12-10"},
    }
    fields.update(overrides)
    return fields


def run_body(shipment_id: uuid.UUID, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "shipment_id": str(shipment_id),
        "fields": matrix(),
        "documents": ["MASTER", "CI", "PL", "BL_DRAFT"],
        "as_of": "2026-12-01",
    }
    body.update(kw)
    return body


async def create_lc(
    client: httpx.AsyncClient, ws: Workspace, text: str = MT700_FULL, **kw: Any
) -> dict[str, Any]:
    r = await client.post(
        "/api/v1/letters-of-credit", json={"mt700": text, **kw}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    return r.json()
