"""Typed output of a desk's selector task (`desk_plan_<desk>`, ADR 0210 §4.2 step 4).

The action-selector pattern: the model returns only ids of candidates code built, an optional
deferral and a reason code from a closed list. It cannot name an action, a recipient, an amount
or a message. Ids outside the offered set are refused by the runtime (and, once the router
builds per-call `Literal` schemas, by the schema itself). `note` is a short explanation shown
as "why" on the case; nothing acts on it.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.core.desk_constants import MAX_CANDIDATES, SELECTION_NOTE_MAX, SelectionReason


class SelectedCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: Annotated[str, StringConstraints(min_length=1, max_length=120)] = Field(
        description="The id of one offered candidate, copied exactly."
    )
    defer_until: AwareDatetime | None = Field(
        default=None,
        description="Do it later, at this time; never after the item's deadline.",
    )
    reason_code: SelectionReason


class DeskSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    selected: list[SelectedCandidate] = Field(default_factory=list, max_length=MAX_CANDIDATES)
    note: Annotated[str, StringConstraints(max_length=SELECTION_NOTE_MAX)] | None = None
