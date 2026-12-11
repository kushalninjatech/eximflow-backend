"""Problem codes per route: `x-problem-codes` in the OpenAPI contract (#972).

Services raise `AppError`s whose `details.code` names the problem (`line_packed`). A route opts in
by declaring the codes it can answer with, next to its screens:

    @router.post(
        "/{shipment_id}/split",
        openapi_extra={**screens("SHP-17"), **problems(LINE_PACKED, LINE_RESERVED)},
    )

`build_openapi` then lists them on the operation (`x-problem-codes`, sorted by status and code)
and adds one named example per code under the matching 4xx response. Under `APP_ENV=test` a
route that has opted in and raises a `(code, status)` it did not declare answers 500
`problem_code_undeclared` (elsewhere it is only logged), so the declaration can't go stale.

The definitions live in one module per feature area under this package; codes that any route can
answer with through shared dependencies are `GLOBAL_PROBLEM_CODES`, listed once at the document
root (`x-problem-codes-global`) and never declared per route. Pure Python: stdlib only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

PROBLEM_CODES_EXTENSION: Final = "x-problem-codes"
GLOBAL_PROBLEM_CODES_EXTENSION: Final = "x-problem-codes-global"
ALLOWED_STATUSES: Final = frozenset({400, 403, 404, 409, 422, 429, 503})
CODE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


@dataclass(frozen=True)
class ProblemCode:
    """One problem a route can answer with: its `details.code`, HTTP status, a one-sentence
    description and sample values of its extension fields (everything in `details` but `code`)."""

    code: str
    status: int
    description: str
    example: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not CODE.match(self.code):
            raise ValueError(f"problem code must be snake_case, 2-64 characters: {self.code!r}")
        if self.status not in ALLOWED_STATUSES:
            raise ValueError(
                f"problem code {self.code!r}: status {self.status} is not one of "
                f"{sorted(ALLOWED_STATUSES)}"
            )
        if "code" in self.example:
            raise ValueError(f"problem code {self.code!r}: the example must not carry `code`")
        if not self.description.strip():
            raise ValueError(f"problem code {self.code!r}: a description is required")

    @property
    def key(self) -> tuple[str, int]:
        return (self.code, self.status)

    @property
    def extensions(self) -> tuple[str, ...]:
        return tuple(sorted(self.example))

    def entry(self) -> dict[str, Any]:
        """The `x-problem-codes` item."""
        return {
            "code": self.code,
            "status": self.status,
            "extensions": list(self.extensions),
            "description": self.description,
        }

    def details(self) -> dict[str, Any]:
        """A sample `details` object: the code, then the example's fields as written."""
        return {"code": self.code, **self.example}


# Every code declared through `problems(...)` (or global), by `(code, status)`: where
# `build_openapi` finds the example of an `x-problem-codes` entry. One definition per pair.
_DEFINITIONS: dict[tuple[str, int], ProblemCode] = {}


def _entries(codes: tuple[ProblemCode, ...]) -> list[dict[str, Any]]:
    seen: set[tuple[str, int]] = set()
    for c in codes:
        if not isinstance(c, ProblemCode):
            raise ValueError(f"not a ProblemCode: {c!r}")
        if c.key in seen:
            raise ValueError(f"problem code declared twice: {c.code} ({c.status})")
        known = _DEFINITIONS.get(c.key)
        if known is not None and known != c:
            raise ValueError(f"problem code defined twice, differently: {c.code} ({c.status})")
        seen.add(c.key)
    for c in codes:
        _DEFINITIONS.setdefault(c.key, c)
    return [c.entry() for c in sorted(codes, key=lambda c: (c.status, c.code))]


def definition(code: str, status: int) -> ProblemCode | None:
    """The declared `ProblemCode` of an `x-problem-codes` entry (None: never declared)."""
    return _DEFINITIONS.get((code, status))


def problems(*codes: ProblemCode) -> dict[str, Any]:
    """`openapi_extra` for an endpoint: the problem codes it can answer with. No arguments means
    "declared: no coded problems" (still checked)."""
    return {PROBLEM_CODES_EXTENSION: _entries(codes)}


def declared(openapi_extra: Mapping[str, Any] | None) -> frozenset[tuple[str, int]] | None:
    """The `(code, status)` pairs a route declares, or None when it has not opted in."""
    if not openapi_extra:
        return None
    entries = openapi_extra.get(PROBLEM_CODES_EXTENSION)
    if entries is None:
        return None
    return frozenset((str(e["code"]), int(e["status"])) for e in entries)


GLOBAL_PROBLEM_CODES: Final[tuple[ProblemCode, ...]] = (
    ProblemCode(
        "api_key_route_not_public",
        403,
        "This operation can't be called with an API key.",
    ),
    ProblemCode(
        "api_key_scope_missing",
        403,
        "The API key doesn't have the scope this operation needs.",
        {"scope": "shipments:read"},
    ),
    ProblemCode(
        "api_key_ip_denied",
        403,
        "The API key may not be used from this IP address.",
    ),
    ProblemCode(
        "api_key_rate_limited",
        429,
        "The API key made too many requests; try again after the Retry-After seconds.",
    ),
    ProblemCode(
        "linked_record",
        422,
        "This links to a record that doesn't exist in your workspace, or one other records "
        "still depend on.",
        {"constraint": "fk_shipments_customer_id_parties"},
    ),
)
GLOBAL_CODES: Final[frozenset[str]] = frozenset(c.code for c in GLOBAL_PROBLEM_CODES)


def global_entries() -> list[dict[str, Any]]:
    """The `x-problem-codes-global` list at the document root."""
    return _entries(GLOBAL_PROBLEM_CODES)
