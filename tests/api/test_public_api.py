"""The public API (ADR 0146): the same contract with an `x-public` subset, each operation with the
scope a key needs, and an exported public document that holds exactly that subset."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.core.platform_constants import ApiScope
from app.core.public_api import (
    API_KEY_SCHEME,
    PUBLIC_EXTENSION,
    PUBLIC_OPERATIONS,
    SCOPE_EXTENSION,
    operations_for,
    public_spec,
    required_scope,
)

ROOT = Path(__file__).resolve().parents[2]
NEVER_PUBLIC_PREFIXES = (
    "/api/v1/api-keys",
    "/api/v1/api-scopes",
    "/api/v1/roles",
    "/api/v1/permissions",
    "/api/v1/webhook",
    "/api/v1/workspace",
    "/api/v1/approvals",
    "/api/v1/messages",
    "/api/v1/outbox",
    "/api/v1/automations",
    "/api/v1/settings",
    "/api/v1/integrations",
    "/api/v1/me",
)


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    from app.main import create_app

    return create_app().openapi()


def _ops(spec: dict[str, Any]) -> dict[str, tuple[str, str, dict[str, Any]]]:
    return {
        op["operationId"]: (path, method, op)
        for path, item in spec["paths"].items()
        for method, op in item.items()
    }


def test_every_public_operation_exists_and_is_flagged_with_its_scope(
    spec: dict[str, Any],
) -> None:
    ops = _ops(spec)
    missing = sorted(set(PUBLIC_OPERATIONS) - set(ops))
    assert missing == []
    for name, scope in PUBLIC_OPERATIONS.items():
        _, _, op = ops[name]
        assert op[PUBLIC_EXTENSION] is True
        assert op[SCOPE_EXTENSION] == scope.value
    flagged = {name for name, (_, _, op) in ops.items() if op.get(PUBLIC_EXTENSION)}
    assert flagged == set(PUBLIC_OPERATIONS)


def test_writes_need_write_scopes_and_reads_read_scopes(spec: dict[str, Any]) -> None:
    ops = _ops(spec)
    for name, scope in PUBLIC_OPERATIONS.items():
        _, method, _ = ops[name]
        if method == "get":
            assert scope.value.endswith(":read"), name
        else:
            assert scope.value.endswith(":write"), name


def test_management_and_money_movement_are_never_public(spec: dict[str, Any]) -> None:
    for name in PUBLIC_OPERATIONS:
        path, method, _ = _ops(spec)[name]
        assert not path.startswith(NEVER_PUBLIC_PREFIXES), (method, path)
        assert method != "delete", path


def test_public_operations_offer_the_api_key_scheme(spec: dict[str, Any]) -> None:
    assert spec["components"]["securitySchemes"][API_KEY_SCHEME]["scheme"] == "bearer"
    for name in PUBLIC_OPERATIONS:
        _, _, op = _ops(spec)[name]
        if op.get("security"):
            assert {API_KEY_SCHEME: []} in op["security"]


def test_public_spec_holds_exactly_the_public_subset_and_resolves(spec: dict[str, Any]) -> None:
    public = public_spec(spec)
    names = {op["operationId"] for item in public["paths"].values() for op in item.values()}
    assert names == set(PUBLIC_OPERATIONS)
    text = json.dumps(public)
    schemas = public["components"]["schemas"]
    for ref in {part.split('"')[0] for part in text.split('"$ref": "#/components/schemas/')[1:]}:
        assert ref in schemas, ref
    assert len(schemas) < len(spec["components"]["schemas"])
    assert "Problem" in schemas
    assert public["info"]["title"].endswith("public API")
    # The input is untouched.
    assert len(spec["paths"]) > len(public["paths"])


def test_scope_lookups() -> None:
    assert required_scope("list_shipments") is ApiScope.SHIPMENTS_READ
    assert required_scope("create_api_key") is None
    assert required_scope(None) is None
    assert "list_shipments" in operations_for(ApiScope.SHIPMENTS_READ)
    assert all(operations_for(s) for s in ApiScope if s is not ApiScope.REFERENCE_READ)


def test_export_script_writes_the_public_document(tmp_path: Path) -> None:
    out = tmp_path / "openapi.public.json"
    subprocess.run(  # noqa: S603 - our own script, fixed arguments
        [sys.executable, str(ROOT / "scripts" / "export_public_openapi.py"), str(out)],
        check=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    doc = json.loads(out.read_text())
    names = {op["operationId"] for item in doc["paths"].values() for op in item.values()}
    assert names == set(PUBLIC_OPERATIONS)
