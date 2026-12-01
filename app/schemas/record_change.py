"""The payload of an `apply_record_change` approval (ADR 0210 §4.4, ADR 0211).

A record change AI read or worked out ("set ETD from the forwarder's booking confirmation",
"record container MSCU1234565 from the BL draft") is never written by AI. It is proposed with:

- the record and the version AI saw (`expected_version`): approving applies it at that version,
  so a record a person changed since is a 409 and the desk re-plans;
- the change as the record's own typed proposal (for shipments, a `ShipmentProposal` of an
  allowed kind, `app/services/record_changes.py`);
- evidence (hard rule 5): the document page or message the value came from, with a short quote;
- before/after lines for the Approvals screen.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import Field, JsonValue, StringConstraints

from app.schemas.common import StrictModel


class RecordRef(StrictModel):
    type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,39}$")]
    id: uuid.UUID
    expected_version: Annotated[int, Field(ge=1)]


class EvidenceRef(StrictModel):
    kind: Literal["document", "message", "tracking_event", "record"]
    id: uuid.UUID
    page: Annotated[int, Field(ge=1, le=10_000)] | None = None
    # A short quote of the source (shown to the person deciding; never acted on).
    quote: Annotated[str, StringConstraints(max_length=300)] | None = None


class ChangeLine(StrictModel):
    """One changed field for display: `field` and its value before and after."""

    field: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{0,63}$")]
    before: JsonValue = None
    after: JsonValue = None


class RecordChangePayload(StrictModel):
    record: RecordRef
    # The record's own typed change, as JSON (validated against the record type on approval).
    change: dict[str, JsonValue]
    evidence: Annotated[list[EvidenceRef], Field(min_length=1, max_length=10)]
    lines: Annotated[list[ChangeLine], Field(max_length=20)] = Field(default_factory=list)
