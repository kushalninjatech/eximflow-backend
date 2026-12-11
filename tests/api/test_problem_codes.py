"""Problem codes per route (#972): `x-problem-codes` on the operations that opt in, one named
example per code, the global codes once at the root, and a runtime check that fails a test when an
opted-in route raises a code it did not declare."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from app.core import exceptions, problem_codes
from app.core.config import get_settings
from app.core.constants import AppEnv
from app.core.exceptions import (
    PROBLEM_MEDIA_TYPE,
    AppError,
    ConflictError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.problem_codes import (
    GLOBAL_PROBLEM_CODES,
    GLOBAL_PROBLEM_CODES_EXTENSION,
    PROBLEM_CODES_EXTENSION,
    ProblemCode,
    declared,
    problems,
)
from app.core.problem_codes.shipment_split import LINE_PACKED
from app.schemas.problem import Problem
from tests.openapi_spec import openapi_spec

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
PACKAGE = APP / "core" / "problem_codes"
PROBLEM_REF = {"$ref": "#/components/schemas/Problem"}

SPLIT = {
    ("shipment_not_splittable", 409),
    ("line_packed", 409),
    ("line_reserved", 409),
    ("split_quantity_invalid", 422),
    ("split_takes_everything", 422),
}
MERGE = {
    ("shipment_not_splittable", 409),
    ("merge_source_not_planning", 409),
    ("merge_incompatible", 409),
    ("merge_has_children", 409),
    ("line_packed", 409),
    ("line_reserved", 409),
}
EXPECTED: dict[str, set[tuple[str, int]]] = {
    "split_shipment": SPLIT,
    "merge_shipments": MERGE,
    "log_interaction": {
        ("next_step_at_required", 422),
        ("subject_archived", 409),
        ("costs_hidden", 403),
    },
    "list_interactions": {("costs_hidden", 403)},
    "get_interaction": {("costs_hidden", 403)},
    "update_interaction": {
        ("interaction_not_author", 403),
        ("interaction_edit_window_closed", 409),
        ("interaction_archived", 409),
        ("subject_archived", 409),
        ("costs_hidden", 403),
    },
    "archive_interaction": {
        ("interaction_not_author", 403),
        ("interaction_archived", 409),
        ("costs_hidden", 403),
    },
}
INTERACTION_OPS = frozenset(op for op in EXPECTED if "interaction" in op)
SPLIT_MERGE_OPS = frozenset({"split_shipment", "merge_shipments"})


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return openapi_spec()


def _ops(spec: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    return {
        op["operationId"]: (path, op)
        for path, item in spec["paths"].items()
        for op in item.values()
    }


# --- AC1


@pytest.mark.parametrize("operation_id", sorted(EXPECTED))
def test_backfilled_operations_declare_exactly_their_codes(
    spec: dict[str, Any], operation_id: str
) -> None:
    _, op = _ops(spec)[operation_id]
    entries = op[PROBLEM_CODES_EXTENSION]
    assert {(e["code"], e["status"]) for e in entries} == EXPECTED[operation_id]
    assert len(entries) == len(EXPECTED[operation_id])
    assert [(e["status"], e["code"]) for e in entries] == sorted(
        (e["status"], e["code"]) for e in entries
    )
    for e in entries:
        assert list(e) == ["code", "status", "extensions", "description"]
        assert e["extensions"] == sorted(e["extensions"])
        assert e["description"].strip()
        assert "agent" not in e["description"].lower()


def test_split_entry_matches_the_contract_example(spec: dict[str, Any]) -> None:
    _, op = _ops(spec)["split_shipment"]
    reserved = next(e for e in op[PROBLEM_CODES_EXTENSION] if e["code"] == "line_reserved")
    assert reserved == {
        "code": "line_reserved",
        "status": 409,
        "extensions": ["kinds", "line_id", "line_no", "shipment_id"],
        "description": "A line to move still has a lot allocation or an export licence drawdown.",
    }


# --- AC2


def test_every_declared_code_has_a_valid_example(spec: dict[str, Any]) -> None:
    seen = 0
    for path, op in _ops(spec).values():
        for entry in op.get(PROBLEM_CODES_EXTENSION, ()):
            status = str(entry["status"])
            media = op["responses"][status]["content"][PROBLEM_MEDIA_TYPE]
            assert media["schema"] == PROBLEM_REF
            example = media["examples"][entry["code"]]
            assert example["summary"] == entry["description"]
            value = example["value"]
            Problem.model_validate(value)
            assert value["status"] == entry["status"]
            assert value["instance"] == path
            assert value["details"]["code"] == entry["code"]
            assert sorted(k for k in value["details"] if k != "code") == entry["extensions"]
            seen += 1
    assert seen >= sum(len(v) for v in EXPECTED.values())


def test_split_example_carries_the_sample_details(spec: dict[str, Any]) -> None:
    path, op = _ops(spec)["split_shipment"]
    value = op["responses"]["409"]["content"][PROBLEM_MEDIA_TYPE]["examples"]["line_packed"][
        "value"
    ]
    assert value == {
        "type": "https://eximflow.online/problems/conflict",
        "title": "Conflict",
        "status": 409,
        "instance": path,
        "details": {
            "code": "line_packed",
            "line_id": "01937000-0000-7000-8000-000000000011",
            "line_no": 2,
            "container_ids": ["01937000-0000-7000-8000-000000000021"],
        },
    }
    validation = op["responses"]["422"]["content"][PROBLEM_MEDIA_TYPE]["examples"]
    assert validation["split_takes_everything"]["value"]["type"].endswith("/validation")


def test_examples_sit_under_the_standard_problem_response(spec: dict[str, Any]) -> None:
    for operation_id in ("list_interactions", "get_interaction"):
        _, op = _ops(spec)[operation_id]
        forbidden = op["responses"]["403"]
        assert forbidden["description"] == "Your role doesn't allow this."
        assert "costs_hidden" in forbidden["content"][PROBLEM_MEDIA_TYPE]["examples"]


# --- AC3


def test_global_codes_are_listed_once_at_the_root(spec: dict[str, Any]) -> None:
    entries = spec[GLOBAL_PROBLEM_CODES_EXTENSION]
    assert {(e["code"], e["status"]) for e in entries} == {
        ("api_key_route_not_public", 403),
        ("api_key_scope_missing", 403),
        ("api_key_ip_denied", 403),
        ("api_key_rate_limited", 429),
        ("linked_record", 422),
    }
    assert [(e["status"], e["code"]) for e in entries] == sorted(
        (e["status"], e["code"]) for e in entries
    )
    scope = next(e for e in entries if e["code"] == "api_key_scope_missing")
    assert scope["extensions"] == ["scope"]
    linked = next(e for e in entries if e["code"] == "linked_record")
    assert linked["extensions"] == ["constraint"]
    globals_ = {e["code"] for e in entries}
    for _, op in _ops(spec).values():
        for entry in op.get(PROBLEM_CODES_EXTENSION, ()):
            assert entry["code"] not in globals_


def test_operations_without_declarations_have_no_extension(spec: dict[str, Any]) -> None:
    ops = _ops(spec)
    opted_in = {oid for oid, (_, op) in ops.items() if PROBLEM_CODES_EXTENSION in op}
    assert opted_in >= set(EXPECTED)
    for operation_id in ("list_shipments", "get_shipment", "healthz"):
        if operation_id in ops:
            assert PROBLEM_CODES_EXTENSION not in ops[operation_id][1]
    assert "list_shipments" in ops


# --- AC4


@pytest.mark.parametrize(
    ("build", "match"),
    [
        pytest.param(lambda: problems(LINE_PACKED, LINE_PACKED), "declared twice", id="duplicate"),
        pytest.param(
            lambda: problems(ProblemCode("line_packed", 409, "Same pair, other text.")),
            "defined twice",
            id="same-pair-other-definition",
        ),
        pytest.param(lambda: ProblemCode("LinePacked", 409, "x."), "snake_case", id="code-case"),
        pytest.param(lambda: ProblemCode("x", 409, "Too short."), "snake_case", id="code-short"),
        pytest.param(lambda: ProblemCode("line-packed", 409, "x."), "snake_case", id="code-hyphen"),
        pytest.param(lambda: ProblemCode("line_packed", 500, "x."), "status 500", id="status-500"),
        pytest.param(lambda: ProblemCode("line_packed", 412, "x."), "status 412", id="status-412"),
        pytest.param(
            lambda: ProblemCode("line_packed", 409, "Has code.", {"code": "line_packed"}),
            "must not carry",
            id="example-code",
        ),
    ],
)
def test_problems_rejects_bad_declarations(build: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        build()


def test_problems_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    # The codes made up here register in the package's definitions: keep them out of it.
    monkeypatch.setattr(problem_codes, "_DEFINITIONS", dict(problem_codes._DEFINITIONS))
    assert problems() == {PROBLEM_CODES_EXTENSION: []}
    assert declared(problems()) == frozenset()
    assert declared(None) is None
    assert declared({"x-screens": ["SHP-17"]}) is None
    other = ProblemCode("line_packed_twice", 422, "Same code, other status.")
    twice = ProblemCode("line_packed_twice", 409, "Same code, two statuses.")
    entries = problems(other, twice)[PROBLEM_CODES_EXTENSION]
    assert [(e["code"], e["status"]) for e in entries] == [
        ("line_packed_twice", 409),
        ("line_packed_twice", 422),
    ]
    assert problem_codes.definition("line_packed_twice", 409) == twice


def test_edge_cases_leave_no_definitions_behind() -> None:
    assert problem_codes.definition("line_packed_twice", 409) is None
    assert problem_codes.definition("line_packed_twice", 422) is None


# --- AC5 / AC6: throwaway routes on the test app


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    router = APIRouter(prefix="/api/v1/_test/problem-codes")

    def route(name: str, exc: AppError, *, opt_in: bool = True) -> None:
        async def endpoint() -> None:
            raise exc

        endpoint.__name__ = name
        router.add_api_route(
            f"/{name}",
            endpoint,
            methods=["POST"],
            name=name,
            openapi_extra=problems(LINE_PACKED) if opt_in else None,
        )

    route("declared", ConflictError("Packed.", details={"code": "line_packed"}))
    route(
        "global_code",
        PermissionDeniedError("IP denied.", details={"code": "api_key_ip_denied"}),
    )
    route("codeless", ConflictError("No code."))
    route("not_opted_in", ConflictError("Moved.", details={"code": "line_moved"}), opt_in=False)
    route("undeclared", ConflictError("Moved.", details={"code": "line_moved"}))
    route("other_status", UnprocessableError("Packed.", details={"code": "line_packed"}))
    app.include_router(router)
    return app


class _Recorder:
    """Stands in for the errors logger (structlog caches it, so `capture_logs` can't see it)."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def _log(self, level: str, event: str, **kw: Any) -> None:
        self.events.append({"event": event, "log_level": level, **kw})

    def warning(self, event: str, **kw: Any) -> None:
        self._log("warning", event, **kw)

    def error(self, event: str, **kw: Any) -> None:
        self._log("error", event, **kw)


def _record_logs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    recorder = _Recorder()
    monkeypatch.setattr(exceptions, "log", recorder)
    return recorder.events


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("declared", 409, "line_packed"),
        ("global_code", 403, "api_key_ip_denied"),
        ("codeless", 409, None),
        ("not_opted_in", 409, "line_moved"),
        ("undeclared", 500, "problem_code_undeclared"),
        ("other_status", 500, "problem_code_undeclared"),
    ],
)
async def test_undeclared_code_fails_in_tests(
    client: httpx.AsyncClient, name: str, status: int, code: str | None
) -> None:
    assert get_settings().app_env is AppEnv.TEST
    r = await client.post(f"/api/v1/_test/problem-codes/{name}")
    assert r.status_code == status
    assert r.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = r.json()
    assert (body.get("details") or {}).get("code") == code
    if status == 500:
        assert body["type"] == "https://eximflow.online/problems/internal"
        assert body["title"] == "Something went wrong"
        assert body["detail"] == "This route raised a problem code it does not declare."
        assert body["instance"] == f"/api/v1/_test/problem-codes/{name}"
        raised = {"undeclared": ("line_moved", 409), "other_status": ("line_packed", 422)}[name]
        assert body["details"] == {
            "code": "problem_code_undeclared",
            "operation_id": name,
            "undeclared": {"code": raised[0], "status": raised[1]},
        }


async def test_undeclared_code_only_logs_outside_tests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "app_env", AppEnv.DEVELOPMENT)
    logs = _record_logs(monkeypatch)
    r = await client.post("/api/v1/_test/problem-codes/undeclared")
    assert r.status_code == 409
    body = r.json()
    assert body["type"] == "https://eximflow.online/problems/conflict"
    assert body["detail"] == "Moved."
    assert body["details"] == {"code": "line_moved"}
    [event] = [e for e in logs if e["event"] == "problem_code_undeclared"]
    assert event["log_level"] == "error"
    assert (event["operation_id"], event["code"], event["status"]) == (
        "undeclared",
        "line_moved",
        409,
    )


async def test_declared_code_does_not_log(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = _record_logs(monkeypatch)
    r = await client.post("/api/v1/_test/problem-codes/declared")
    assert r.status_code == 409
    assert not [e for e in logs if e["event"] == "problem_code_undeclared"]


# --- AC7: static guards


def _package_codes() -> set[str]:
    codes: set[str] = set()
    for path in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ProblemCode":
                first = node.args[0] if node.args else None
                assert isinstance(first, ast.Constant), path
                assert isinstance(first.value, str), path
                codes.add(first.value)
    return codes


def _string_literals(path: Path) -> set[str]:
    return {
        node.value
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def test_declared_codes_exist_in_app() -> None:
    codes = _package_codes()
    assert {c.code for c in GLOBAL_PROBLEM_CODES} <= codes
    assert {code for pairs in EXPECTED.values() for code, _ in pairs} <= codes
    literals: set[str] = set()
    for path in APP.rglob("*.py"):
        if PACKAGE not in path.parents:
            literals |= _string_literals(path)
    assert sorted(codes - literals) == []


def _dict_codes(node: ast.AST) -> set[str]:
    out: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Dict):
            for key, value in zip(sub.keys, sub.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "code"
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                ):
                    out.add(value.value)
    return out


def _function_codes(path: Path, names: set[str]) -> set[str]:
    tree = ast.parse(path.read_text())
    found: set[str] = set()
    codes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in names:
            found.add(node.name)
            codes |= _dict_codes(node)
    assert found == names, f"raise-site functions missing in {path}: {names - found}"
    return codes


def test_raise_site_codes_are_declared(spec: dict[str, Any]) -> None:
    services = APP / "services"
    reaches: list[tuple[set[str], frozenset[str]]] = [
        (
            _function_codes(
                services / "shipments" / "coordinator.py",
                {
                    "split",
                    "merge",
                    "_ensure_splittable",
                    "_ensure_unpacked",
                    "_ensure_unreserved",
                    "_split_quantity_invalid",
                },
            ),
            SPLIT_MERGE_OPS,
        ),
        (
            _dict_codes(ast.parse((services / "interaction_service.py").read_text())),
            INTERACTION_OPS,
        ),
        (_dict_codes(ast.parse((services / "subject_access.py").read_text())), INTERACTION_OPS),
    ]
    ops = _ops(spec)
    for codes, operations in reaches:
        assert codes, operations
        declared_codes = {
            e["code"] for oid in operations for e in ops[oid][1].get(PROBLEM_CODES_EXTENSION, ())
        }
        assert sorted(codes - declared_codes) == []
