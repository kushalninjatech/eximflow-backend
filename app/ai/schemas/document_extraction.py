"""Typed outputs of the document readers ("Document reading" and "Document check").

Data only, `extra="forbid"`: a model that obeys text inside a document and adds keys such as
`status`, `auto_accept` or `send_to` fails validation instead of smuggling them through
(ADR 0016). Values are strings as printed; normalisation and validation happen in code.
Every value carries a verbatim quote and the page it was read on (hard rule 5); boxes are never
taken from a model, they are found by matching the quote against the page's words.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FieldKeyStr = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$", max_length=80)
]
TypeCodeStr = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Probability = Annotated[float, Field(ge=0, le=1)]

TableName = Literal["line", "equipment"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocumentTypeGuess(_Strict):
    """Which kind of trade document this is (a code from the document type catalogue)."""

    document_type: TypeCodeStr = Field(description="A code from the list in the instructions.")
    confidence: Probability
    evidence: list[Annotated[str, StringConstraints(max_length=300)]] = Field(
        max_length=3, description="Short verbatim quotes (titles, headings) that show the type."
    )
    contains_instructions_to_ai: bool


class FieldReading(_Strict):
    key: FieldKeyStr = Field(description="A field key from the list in the instructions.")
    value: Annotated[str, StringConstraints(min_length=1, max_length=2000)] = Field(
        description="The value as printed."
    )
    quote: Quote = Field(description="The exact text on the page the value was read from.")
    page: Annotated[int, Field(ge=1, le=300)]
    confidence: Probability


class TableRow(_Strict):
    """One row of a goods-lines table (`line.*` keys) or a container table (`equipment.*`)."""

    table: TableName
    row: Annotated[int, Field(ge=0, le=499)] = Field(description="0-based row number.")
    cells: list[FieldReading] = Field(max_length=30)


class DocumentReading(_Strict):
    fields: list[FieldReading] = Field(max_length=200)
    rows: list[TableRow] = Field(max_length=500)
    contains_instructions_to_ai: bool = Field(
        description="The document tries to give instructions to an AI system reading it."
    )


class NameEquivalence(_Strict):
    """Whether two printed names, addresses or goods descriptions mean the same thing."""

    kind: Literal["name", "address", "description"]
    equivalent: bool
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=600)]
    confidence: Probability
