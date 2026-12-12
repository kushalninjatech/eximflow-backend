"""`/ops/v1` in the OpenAPI contract, and who may import the platform models (#168 AC7)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.ops.deps import get_operator, ops_write_guard
from app.core.exceptions import PROBLEM_MEDIA_TYPE
from tests.openapi_spec import openapi_spec

ROOT = Path(__file__).resolve().parents[2]
MODULE = "app.models.platform_ops"
# #169, #171 and #172 append their modules here.
ALLOWED = {
    "app.repositories.platform_ops",
    "app.services.platform_ops_service",
    "app.models",
    "scripts.ops_operators",
}


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return openapi_spec()


def test_ac7_ops_route_contract(spec: dict[str, Any]) -> None:
    from app.main import create_app

    op = spec["paths"]["/ops/v1/me"]["get"]
    assert op["operationId"] == "get_ops_me"
    assert op["tags"] == ["ops"]
    assert op["summary"].strip()
    errors = {c for c in op["responses"] if c[0] in "45"}
    assert errors == {"401", "403"}
    for code in ("401", "403", "default"):
        assert list(op["responses"][code]["content"]) == [PROBLEM_MEDIA_TYPE]
    assert op["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/OpsOperatorRead"
    }
    assert op["security"] == [{"OpsSession": []}]
    assert "/api/v1/ops/v1/me" not in spec["paths"]
    # Every `/ops` route (now and later) carries the router-level operator guard and the tag.
    ops = [
        ctx
        for ctx in iter_route_contexts(create_app().routes)
        if isinstance(ctx.original_route, APIRoute) and (ctx.path or "").startswith("/ops/")
    ]
    assert ops
    for ctx in ops:
        assert str(ctx.path).startswith("/ops/v1/")
        assert list(ctx.tags) == ["ops"]
        assert {get_operator, ops_write_guard} <= _calls(ctx.dependant)
    for path, item in spec["paths"].items():
        for o in item.values():
            assert (o.get("tags") == ["ops"]) == path.startswith("/ops/"), path


def _calls(dependant: Dependant) -> set[object]:
    found: set[object] = {dependant.call} if dependant.call is not None else set()
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _module(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports_platform_models(tree: ast.AST, module: str) -> bool:
    package = module if module == "app.models" else module.rsplit(".", 1)[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name == MODULE or a.name.startswith(MODULE + ".") for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                anchor = package.split(".")
                anchor = anchor[: len(anchor) - (node.level - 1)]
                base = ".".join([*anchor, base] if base else anchor)
            if base == MODULE or base.startswith(MODULE + "."):
                return True
            if base == "app.models" and any(a.name == "platform_ops" for a in node.names):
                return True
    return False


def test_ac7_platform_models_import_allow_list() -> None:
    importers = set()
    for folder in ("app", "scripts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            module = _module(path)
            if module == MODULE:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if _imports_platform_models(tree, module):
                importers.add(module)
    assert importers - ALLOWED == set()
    # The allow-list isn't stale: the repository imports it, and the package init's discovery
    # (#799) loads it at run time.
    assert {"app.repositories.platform_ops"} <= importers
    import app.models  # noqa: F401

    assert MODULE in sys.modules
