"""Typed output of the LC reader that turns a PDF or scan into SWIFT tags (Document reading, #56).

Data only, `extra="forbid"` (ADR 0016): a document that tells the model to add a field fails
validation instead of smuggling it through. Every tag carries the exact text it was read from and
its page. Code, not the model, puts the tags in canonical order, checks the quotes against the
document text and runs the MT700/MT707 parser.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Probability = Annotated[float, Field(ge=0, le=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SwiftTag(_Strict):
    tag: Annotated[str, StringConstraints(pattern=r"^\d{2}[A-Z]?$")] = Field(
        description="The SWIFT field tag without colons, for example 20, 32B or 45A."
    )
    value: Annotated[str, StringConstraints(min_length=1, max_length=8000)] = Field(
        description="The field's content in SWIFT form, line breaks kept."
    )
    quote: Annotated[str, StringConstraints(min_length=1, max_length=1000)] = Field(
        description="The exact text on the page the value was read from."
    )
    page: Annotated[int, Field(ge=1, le=300)]
    confidence: Probability


class SwiftText(_Strict):
    message_type: Literal["MT700", "MT707"]
    tags: list[SwiftTag] = Field(max_length=120)
