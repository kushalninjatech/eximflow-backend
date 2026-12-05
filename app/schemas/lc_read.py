"""An LC or amendment read from a PDF or scan into SWIFT text (LC-02, LC-05; #56). Nothing is
saved: the person reviews the text in the paste box, then the usual create/amend call parses it."""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class SwiftKind(StrEnum):
    MT700 = "mt700"
    MT707 = "mt707"


class SwiftEvidence(BaseModel):
    tag: Annotated[str, Field(description="The SWIFT tag without colons, for example 32B.")]
    page: Annotated[int, Field(ge=1)]
    quote: Annotated[str, Field(description="Text found verbatim on that page.")]


class SwiftReadingRead(BaseModel):
    text: Annotated[str, Field(description="SWIFT text in canonical tag order, to review.")]
    message_type: Literal["MT700", "MT707"]
    confidence: Annotated[
        float, Field(ge=0, le=1, description="The lowest confidence of any tag read.")
    ]
    unsure: Annotated[list[str], Field(description="Tags to check by hand, for example `:46A:`.")]
    evidence: list[SwiftEvidence]
    parsed_ok: Annotated[bool, Field(description="The MT700/MT707 parser accepts the text.")]
    ai_run_id: uuid.UUID
