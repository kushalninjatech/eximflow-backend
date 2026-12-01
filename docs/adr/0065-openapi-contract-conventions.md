# 0065 · OpenAPI contract conventions: operation ids, problem+json errors, stable export

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0001 (clients generate types from `openapi.json`), BUILD_PROMPT §5

## Context

FastAPI's default `operationId` (`list_shipments_api_v1_shipments_get`) leaks the path and method
into every generated client method and changes when a path changes. Its default 422 response
documents `HTTPValidationError`, which is not what the app returns: every error leaves the API as
RFC 9457 `application/problem+json` (`app.core.exceptions.problem`). Other error statuses were not
documented at all, and a few non-JSON bodies had no schema.

## Decision

1. **operationId = the endpoint function's name** (`generate_unique_id_function=operation_id` on
   the app). Function names are unique across the API; `tests/api/test_openapi.py` fails on a
   duplicate or a name outside `^[a-z][a-z0-9_]{1,79}$`, so a new endpoint can't shadow another's
   client method. Renaming an endpoint function is a breaking change for the clients.
2. **Summaries and tags.** Every operation has a non-empty summary (explicit, or derived from the
   function name) and exactly one tag (its router's).
3. **Errors are one typed shape.** `app/schemas/problem.py` defines `Problem` (`type`, `title`,
   `status`, `instance`, optional `detail`, `traceId`, `details`, `errors: [ValidationIssue]`).
   `app/api/openapi.py` post-processes the generated document once per app: FastAPI's 422 and
   `HTTPValidationError`/`ValidationError` are removed, and each operation lists the problem statuses
   it can return, derived from its dependency tree (so the docs follow the code, not hand-kept
   decorator lists):
   - bearer auth (`get_current_user` anywhere in the tree) → 401 and 403; webhooks → 401 (signature);
   - a path parameter → 404; POST/PUT/PATCH/DELETE → 409;
   - an `If-Match` header → 412 and 428; a multipart body → 413 and 415;
   - any input (path, query, header or body) → 422;
   - always a `default` problem response for 5xx and 503 (a connected service not responding).
   All use `application/problem+json` and `#/components/schemas/Problem`.
4. **Non-JSON bodies are typed**: HTML previews `string`, the SSE stream `string` (text/event-stream),
   Word/Excel exports `string/binary` under their media types, redirects document `Location`.
5. **Stable export.** `make openapi` writes the document with sorted keys; the test exports it in two
   processes with different `PYTHONHASHSEED` values and compares the bytes.

## Consequences

- Clients get readable method names and one error type to handle.
- The post-processing walks FastAPI's route contexts (`iter_route_contexts`), the same view the schema
  generator uses for lazily included routers (FastAPI 0.165); a FastAPI upgrade that changes it is
  caught by the contract test.
- A status an endpoint raises outside these rules (e.g. a service-level 409 on a GET) is still
  covered by `default`; add an explicit `responses=` on the route when a client needs it typed.
