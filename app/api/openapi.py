"""The OpenAPI contract the client repos generate their types from (ADR 0001, ADR 0065).

- operationId = the endpoint function's name (`list_shipments`): short, stable and unique
  (a test fails on a duplicate, so a new endpoint can't silently shadow another's client method);
- every error is `application/problem+json` with the `Problem` schema; each operation lists the
  statuses it can return, derived from its dependencies (auth -> 401/403, path params -> 404,
  writes -> 409, `If-Match` -> 412/428, uploads -> 413/415, any input -> 422) plus a `default`
  problem for the rest (5xx, 503 from a connected service);
- non-JSON bodies (HTML previews, file exports, the SSE stream) carry string schemas;
- the document is built once per app and is deterministic (`make openapi` sorts keys).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from app.api.deps import get_current_user
from app.core.constants import ErrorClass
from app.core.exceptions import PROBLEM_BASE, PROBLEM_MEDIA_TYPE, PROBLEM_TITLES_EN
from app.core.problem_codes import (
    GLOBAL_PROBLEM_CODES_EXTENSION,
    PROBLEM_CODES_EXTENSION,
    definition,
    global_entries,
)
from app.core.public_api import (
    API_KEY_SCHEME,
    PUBLIC_EXTENSION,
    PUBLIC_OPERATIONS,
    SCOPE_EXTENSION,
)
from app.schemas.problem import Problem, ValidationIssue

REF_TEMPLATE = "#/components/schemas/{model}"
PROBLEM_REF = {"$ref": "#/components/schemas/Problem"}
WRITE_METHODS = frozenset({"post", "put", "patch", "delete"})

ERROR_DESCRIPTIONS: dict[str, str] = {
    "400": "The request is not valid.",
    "401": "Sign in required: no or an invalid bearer token (or webhook signature).",
    "403": "Your role doesn't allow this.",
    "404": "Not found in your workspace.",
    "409": "Conflicts with the record's current state.",
    "412": "The record changed since you loaded it (`If-Match` is stale).",
    "413": "The file is too large.",
    "415": "This kind of file isn't supported.",
    "422": "Some fields need attention.",
    "428": "Send `If-Match` with the version you loaded.",
    "429": "Too many requests.",
    "503": "A connected service isn't responding; try again in a few minutes.",
    "default": "Unexpected error (5xx) or a connected service isn't responding (503).",
}

# Bodies that aren't JSON: by media type.
BINARY = {"type": "string", "format": "binary"}
TEXT_SCHEMAS: dict[str, dict[str, Any]] = {
    "text/html": {"type": "string"},
    "text/event-stream": {
        "type": "string",
        "description": "Server-sent events: `id`, `event` and a JSON `data` line per event.",
    },
    "application/octet-stream": BINARY,
}
EXPORT_MEDIA = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)


def operation_id(route: APIRoute) -> str:
    """`generate_unique_id_function`: the endpoint's function name."""
    return route.name


def _tree(dependant: Dependant) -> Iterator[Dependant]:
    yield dependant
    for dep in dependant.dependencies:
        yield from _tree(dep)


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for dep in _tree(dependant):
        if dep is not dependant and dep.call is not None:
            yield dep.call


def error_statuses(route: APIRoute | RouteContext, *, multipart: bool) -> list[str]:
    """Which problem statuses this operation can answer with (besides `default`)."""
    dependant: Dependant = route.dependant
    tags = [str(t) for t in route.tags or ()]
    tree = list(_tree(dependant))
    path_params = [p for d in tree for p in d.path_params]
    header_params = [p for d in tree for p in d.header_params]
    has_input = any(
        d.path_params or d.query_params or d.header_params or d.body_params for d in tree
    )
    methods = {m.lower() for m in route.methods or ()}
    codes: set[str] = set()
    authed = any(call is get_current_user for call in _calls(dependant))
    if authed or "webhooks" in tags:
        codes.add("401")
    if authed:
        codes.add("403")
    if "ops" in tags:  # --- #168 platform operators: the `/ops/v1` operator guard (ADR 0269)
        codes.update({"401", "403"})
    if path_params:
        codes.add("404")
    if methods & WRITE_METHODS:
        codes.add("409")
    headers = {(p.alias or p.name).lower() for p in header_params}
    if "if-match" in headers:
        codes.update({"412", "428"})
    if multipart:
        codes.update({"413", "415"})
    if has_input:
        codes.add("422")
    return sorted(codes)


def _problem_response(code: str) -> dict[str, Any]:
    return {
        "description": ERROR_DESCRIPTIONS[code],
        "content": {PROBLEM_MEDIA_TYPE: {"schema": PROBLEM_REF}},
    }


# The problem `type` of each status a declared problem code can carry (#972).
PROBLEM_CODE_CLASSES: dict[int, ErrorClass] = {
    400: ErrorClass.BAD_REQUEST,
    403: ErrorClass.PERMISSION,
    404: ErrorClass.NOT_FOUND,
    409: ErrorClass.CONFLICT,
    422: ErrorClass.VALIDATION,
    429: ErrorClass.RATE_LIMITED,
    503: ErrorClass.UNAVAILABLE,
}


def _problem_code_examples(path: str, op: dict[str, Any], responses: dict[str, Any]) -> None:
    """One named example per declared problem code (`x-problem-codes`), under the response of
    its status; a status the operation didn't list yet gets the standard problem response."""
    for entry in op.get(PROBLEM_CODES_EXTENSION) or ():
        status = int(entry["status"])
        key = str(status)
        response = responses.setdefault(key, _problem_response(key))
        media = response.setdefault("content", {}).setdefault(
            PROBLEM_MEDIA_TYPE, {"schema": PROBLEM_REF}
        )
        error_class = PROBLEM_CODE_CLASSES[status]
        known = definition(entry["code"], status)
        example = dict(known.example) if known is not None else {}
        media.setdefault("examples", {})[entry["code"]] = {
            "summary": entry["description"],
            "value": {
                "type": PROBLEM_BASE + error_class.value,
                "title": PROBLEM_TITLES_EN[error_class],
                "status": status,
                "instance": path,
                "details": {"code": entry["code"], **example},
            },
        }


def _type_bodies(op: dict[str, Any]) -> None:
    for code, response in op.get("responses", {}).items():
        if code.startswith("3"):
            response.setdefault("headers", {}).setdefault(
                "Location", {"description": "Where to go next.", "schema": {"type": "string"}}
            )
        if not code.startswith("2"):
            continue
        content: dict[str, Any] = response.get("content") or {}
        if "application/octet-stream" in content:
            for media in EXPORT_MEDIA:
                content.setdefault(media, {})
        for media, body in content.items():
            if not body.get("schema"):
                body["schema"] = TEXT_SCHEMAS.get(media, BINARY)


def build_openapi(app: FastAPI, base: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    spec = base()
    components = spec.setdefault("components", {}).setdefault("schemas", {})
    for model in (Problem, ValidationIssue):
        schema = model.model_json_schema(by_alias=True, ref_template=REF_TEMPLATE)
        schema.pop("$defs", None)
        components[model.__name__] = schema
    # Included routers are resolved lazily (FastAPI >= 0.16x): walk the same route contexts the
    # schema generator walks, so router-level dependencies and prefixes are applied.
    routes = {
        (ctx.path_format, method.lower()): ctx
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.original_route, APIRoute) and ctx.include_in_schema
        for method in ctx.methods or ()
    }
    for path, item in spec.get("paths", {}).items():
        for method, op in item.items():
            route = routes.get((path, method))
            if route is None:  # pragma: no cover - every operation comes from an APIRoute
                continue
            body = op.get("requestBody", {}).get("content", {})
            responses: dict[str, Any] = op.setdefault("responses", {})
            # FastAPI's HTTPValidationError isn't what the app returns: replace it.
            responses.pop("422", None)
            for code in error_statuses(route, multipart="multipart/form-data" in body):
                responses.setdefault(code, _problem_response(code))
            responses["default"] = _problem_response("default")
            _problem_code_examples(path, op, responses)
            _type_bodies(op)
            if not op.get("summary"):
                op["summary"] = str(route.name or op["operationId"]).replace("_", " ").capitalize()
    for unused in ("HTTPValidationError", "ValidationError"):
        components.pop(unused, None)
    spec[GLOBAL_PROBLEM_CODES_EXTENSION] = global_entries()
    flag_public(spec)
    return spec


def flag_public(spec: dict[str, Any]) -> None:
    """Mark the public API (ADR 0146): `x-public: true` and the `x-api-scope` a workspace API key
    needs, plus the `ApiKey` bearer scheme as a way to call them."""
    schemes = spec.setdefault("components", {}).setdefault("securitySchemes", {})
    schemes[API_KEY_SCHEME] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "efk_<key_id>.<secret>",
        "description": "A workspace API key (Settings → API keys). It acts for one member, "
        "limited to its scopes, on the operations flagged `x-public`.",
    }
    for item in spec.get("paths", {}).values():
        for op in item.values():
            scope = PUBLIC_OPERATIONS.get(op.get("operationId", ""))
            if scope is None:
                continue
            op[PUBLIC_EXTENSION] = True
            op[SCOPE_EXTENSION] = scope.value
            if op.get("security"):
                op["security"] = [*op["security"], {API_KEY_SCHEME: []}]


def install_openapi(app: FastAPI) -> None:
    """Replace `app.openapi` with the post-processed, cached contract."""
    base = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = build_openapi(app, base)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
