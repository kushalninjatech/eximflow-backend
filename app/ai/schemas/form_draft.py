"""Typed output of "Draft with AI" (`form_draft_text`, `form_draft_vision`; #94 contract).

One root schema for every form kind. #94 narrows `fields.path` per call to the kind's paths with
`narrow_choices`. Values are strings as the source states them; code parses them into the form's
types, verifies each quote appears verbatim in the source and resolves prices, parties and
accounts from master data. Nothing here is taken from the model as a fact (hard rule 3).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Quote = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Probability = Annotated[float, Field(ge=0, le=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DraftEvidence(_Strict):
    source_ref: Annotated[str, StringConstraints(min_length=1, max_length=120)] = Field(
        description="The id of the source block the quote is from, copied exactly."
    )
    page: Annotated[int, Field(ge=1)] | None = None
    quote: Quote = Field(description="Text copied verbatim from the source.")


class FormDraftField(_Strict):
    path: Annotated[str, StringConstraints(min_length=1, max_length=200)] = Field(
        description='Dotted form path, for example "lines.0.quantity".'
    )
    value: Annotated[str, StringConstraints(min_length=1, max_length=2000)] | None = None
    confidence: Probability
    evidence: list[DraftEvidence] = Field(min_length=1, max_length=5)
    reasoning: Annotated[str, StringConstraints(max_length=300)] | None = None


class FormDraft(_Strict):
    fields: list[FormDraftField] = Field(max_length=200)
    missing: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(
        max_length=200, description="Paths the source does not state."
    )
