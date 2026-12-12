"""The OpenAPI contract the client repos generate types from (ADR 0001, ADR 0065): named, unique
operations with summaries and tags, typed bodies, problem+json errors, byte-stable export."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.openapi import ERROR_DESCRIPTIONS
from app.core.exceptions import PROBLEM_MEDIA_TYPE
from app.schemas.problem import Problem
from tests.openapi_spec import openapi_spec

ROOT = Path(__file__).resolve().parents[2]
OPERATION_ID = re.compile(r"^[a-z][a-z0-9_]{1,79}$")
PROBLEM_REF = "#/components/schemas/Problem"

Operation = tuple[str, str, dict[str, Any]]


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return openapi_spec()


def operations(spec: dict[str, Any]) -> list[Operation]:
    return [
        (path, method, op) for path, item in spec["paths"].items() for method, op in item.items()
    ]


def op(spec: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    found: dict[str, Any] = spec["paths"][f"/api/v1{path}"][method]
    return found


def test_schema_is_openapi_3_1_with_operations(spec: dict[str, Any]) -> None:
    assert spec["openapi"].startswith("3.1")
    assert len(operations(spec)) > 200


def test_every_operation_is_named_uniquely(spec: dict[str, Any]) -> None:
    ids = [o.get("operationId") for _, _, o in operations(spec)]
    assert all(isinstance(i, str) and OPERATION_ID.match(i) for i in ids), [
        i for i in ids if not (isinstance(i, str) and OPERATION_ID.match(i))
    ]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    assert duplicates == []


def test_every_operation_has_a_summary_and_one_tag(spec: dict[str, Any]) -> None:
    for path, method, o in operations(spec):
        assert o.get("summary", "").strip(), (method, path)
        assert len(o.get("tags", [])) == 1, (method, path, o.get("tags"))
        assert "agent" not in o["summary"].lower()


def test_every_success_body_is_typed(spec: dict[str, Any]) -> None:
    for path, method, o in operations(spec):
        ok = {c: r for c, r in o["responses"].items() if c[0] in "23"}
        assert ok, (method, path)
        for code, response in ok.items():
            for media, body in (response.get("content") or {}).items():
                assert body.get("schema"), (method, path, code, media)


def test_every_error_is_problem_json(spec: dict[str, Any]) -> None:
    for path, method, o in operations(spec):
        responses = o["responses"]
        assert "default" in responses, (method, path)
        for code, response in responses.items():
            if code[0] in "23" or code == "503":  # readiness reports its own body
                continue
            content = response["content"]
            assert list(content) == [PROBLEM_MEDIA_TYPE], (method, path, code)
            assert content[PROBLEM_MEDIA_TYPE]["schema"] == {"$ref": PROBLEM_REF}
            assert response["description"] == ERROR_DESCRIPTIONS[code]
    dumped = json.dumps(spec)
    assert "HTTPValidationError" not in dumped


@pytest.mark.parametrize(
    ("method", "path", "codes"),
    [
        ("get", "/shipments/{shipment_id}", {"401", "403", "404", "422"}),
        ("patch", "/shipments/{shipment_id}", {"401", "403", "404", "409", "412", "422", "428"}),
        ("post", "/documents", {"401", "403", "409", "413", "415", "422"}),
        ("post", "/webhooks/composio", {"401", "409"}),
        ("get", "/reference/ports", {"422"}),
        ("get", "/reference/countries", set()),
        ("get", "/healthz", set()),
    ],
)
def test_error_statuses_follow_the_dependencies(
    spec: dict[str, Any], method: str, path: str, codes: set[str]
) -> None:
    documented = {c for c in op(spec, method, path)["responses"] if c[0] in "45"}
    assert documented == codes


def test_non_json_bodies_have_schemas(spec: dict[str, Any]) -> None:
    stream = op(spec, "get", "/stream")["responses"]["200"]["content"]
    assert stream["text/event-stream"]["schema"]["type"] == "string"
    export = op(spec, "get", "/generated-documents/{generated_document_id}/export")["responses"][
        "200"
    ]
    assert export["content"]["application/octet-stream"]["schema"]["format"] == "binary"
    page = op(spec, "get", "/documents/{document_id}/pages/{page_number}.png")["responses"]["307"]
    assert "Location" in page["headers"]
    assert "content" not in op(spec, "delete", "/parties/{party_id}")["responses"]["204"]


def test_problem_schema_describes_what_the_app_returns(spec: dict[str, Any]) -> None:
    props = set(spec["components"]["schemas"]["Problem"]["properties"])
    assert props == {
        "type",
        "title",
        "status",
        "instance",
        "detail",
        "traceId",
        "details",
        "errors",
    }
    assert spec["components"]["schemas"]["Problem"]["required"] == [
        "type",
        "title",
        "status",
        "instance",
    ]


async def test_real_errors_validate_against_problem(app: FastAPI) -> None:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        unauthorised = await client.get("/api/v1/shipments")
        invalid = await client.get("/api/v1/reference/ports", params={"limit": "lots"})
        missing = await client.get("/api/v1/no-such-thing")
    for r in (unauthorised, invalid, missing):
        assert r.headers["content-type"] == PROBLEM_MEDIA_TYPE
        body = r.json()
        problem = Problem.model_validate(body)
        assert problem.status == r.status_code
        assert set(body) <= {"type", "title", "status", "instance", "detail", "traceId",
                             "details", "errors"}  # fmt: skip
    assert Problem.model_validate(invalid.json()).errors


def test_export_is_byte_stable_across_processes(tmp_path: Path) -> None:
    outputs = []
    for seed in ("1", "2"):
        out = tmp_path / f"openapi-{seed}.json"
        env = {**os.environ, "PYTHONHASHSEED": seed}
        subprocess.run(  # noqa: S603 - fixed argv: our own export script
            [sys.executable, str(ROOT / "scripts/export_openapi.py"), str(out)],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
            timeout=120,
        )
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0])["paths"]


# Schema names FastAPI qualified by module path (`app__core__x__Name`) because two classes share
# a name; the frontend's typed client loses the plain name. Frozen on dev at #875: it may only
# shrink, never grow (ORCHESTRATOR §3c).
MODULE_QUALIFIED_ALLOWLIST = frozenset(
    {
        "app__core__buying_constants__MatchStatus",
        "app__core__buying_constants__MatchType",
        "app__core__compose_constants__ExportFormat",
        "app__core__desk_constants__CandidateOutcome",
        "app__core__document_constants__EvidenceSource",
        "app__core__document_constants__FieldStatus",
        "app__core__order_constants__EvidenceSource",
        "app__core__order_constants__FieldStatus",
        "app__core__order_constants__IncotermCode",
        "app__core__order_constants__PaymentMethod",
        "app__core__payment_constants__CertificateStatus",
        "app__core__pricing_constants__CandidateOutcome",
        "app__core__quality_constants__CertificateStatus",
        "app__core__record_constants__ExportFormat",
        "app__core__rules_constants__IncotermCode",
        "app__core__rules_constants__PackingMaterial",
        "app__core__rules_constants__PaymentMethod",
        "app__core__rules_constants__TransportMode",
        "app__core__screening_constants__MatchStatus",
        "app__core__screening_constants__MatchType",
        "app__core__shipment_constants__IncotermCode",
        "app__core__shipment_constants__PackingMaterial",
        "app__core__shipment_constants__PaymentMethod",
        "app__core__shipment_constants__TransportMode",
        "app__packs__facts__TransportMode",
        "app__rules__checks__model__EvidenceSource",
        "app__schemas__bank_facility__DrawdownCreate",
        "app__schemas__bank_submission__DiscrepancyRead",
        "app__schemas__buyer_po__EvidenceRead",
        "app__schemas__check__DiscrepancyRead",
        "app__schemas__country_pack__DeadlineRead",
        "app__schemas__country_pack__EvidenceRead",
        "app__schemas__customs__ChecklistRead",
        "app__schemas__customs__IssueRead",
        "app__schemas__customs__MoneyTotal",
        "app__schemas__document__EvidenceRead",
        "app__schemas__export_controls__DrawdownCreate",
        "app__schemas__intake__RequiredDocumentRead",
        "app__schemas__onboarding__ChecklistItemRead",
        "app__schemas__onboarding__ChecklistRead",
        "app__schemas__operations__DocumentsSummary",
        "app__schemas__orders__RequirementCreate",
        "app__schemas__orders__RequirementUpdate",
        "app__schemas__party__MoneyTotal",
        "app__schemas__payments__CertificateRead",
        "app__schemas__payments__CurrencyAmount",
        "app__schemas__product_catalog__IssueRead",
        "app__schemas__quality__CertificateRead",
        "app__schemas__records__ChecklistItemRead",
        "app__schemas__records__TaskRead",
        "app__schemas__sales__CurrencyAmount",
        "app__schemas__shipment__MoneyTotal",
        "app__schemas__shipment__TaskRead",
        "app__schemas__shipment_execution__DeadlineRead",
        "app__schemas__shipment_execution__DocumentsSummary",
        "app__schemas__shipment_execution__RequirementCreate",
        "app__schemas__shipment_execution__RequirementUpdate",
        "app__schemas__shipment_requirement__RequiredDocumentRead",
    }
)

RENAMED_SCHEMAS = (
    "SalesPipelineStage",
    "DashboardPipelineStage",
    "AccountingSyncStatus",
    "TallySyncStatus",
    "CustomsDeclarationStatus",
    "InsuranceDeclarationStatus",
    "OriginCertificateToCancelled",
    "InsuranceDeclarationToCancelled",
    "OnboardingImportEvidenceRead",
)


def test_no_new_module_qualified_schema_names(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    new = sorted(
        n for n in schemas if n.startswith("app__") and n not in MODULE_QUALIFIED_ALLOWLIST
    )
    assert new == [], (
        f"{new} are module-qualified OpenAPI schema names: two classes share a name. "
        "Rename the class so its schema name is explicit and unique, ORCHESTRATOR §3c."
    )
    assert [n for n in RENAMED_SCHEMAS if n not in schemas] == []
    assert [
        n
        for n in schemas
        if n.startswith("app__") and any(n.endswith("__" + r) for r in RENAMED_SCHEMAS)
    ] == []
    assert sorted(MODULE_QUALIFIED_ALLOWLIST - set(schemas)) == [], (
        "an allowlisted name is gone: delete it from MODULE_QUALIFIED_ALLOWLIST (the list only shrinks)"
    )
