"""RFC 9457 problem details, as `app.core.exceptions.problem` renders every error (ADR 0065).

Documentation models: the handlers build the body; these describe it in OpenAPI so clients get
one typed error shape (`application/problem+json`) for every status.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ValidationIssue(BaseModel):
    """One field that needs attention (422): from request validation, or from a business rule
    that checks a field (a tax id its country pack refuses), in the same shape."""

    loc: list[str | int] = Field(description="Where the value is: body, query, path or header.")
    msg: str
    type: str


class Problem(BaseModel):
    """An error: a stable `type` URI, a display `title`, the HTTP `status`, and safe details."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "type": "https://eximflow.online/problems/not-found",
                    "title": "Not found",
                    "status": 404,
                    "instance": "/api/v1/shipments/01937000-0000-7000-8000-000000000377",
                    "detail": "Shipment not found.",
                    "traceId": "01a23059c0de4c0de4c0de4c0de4c0d",
                }
            ]
        }
    )

    type: str = Field(description="https://eximflow.online/problems/<error class>")
    title: str
    status: int
    instance: str = Field(description="The request path.")
    detail: str | None = Field(default=None, description="Safe to show to the person.")
    trace_id: str | None = Field(
        default=None, alias="traceId", description="Quote it to support; matches x-request-id."
    )
    details: dict[str, Any] | None = Field(
        default=None, description="Machine-readable specifics, e.g. {'code': 'already_booked'}."
    )
    errors: list[ValidationIssue] | None = Field(
        default=None,
        description="Fields that need attention (422): request validation, and field-level "
        "business rules such as tax ids checked by the country pack.",
    )
