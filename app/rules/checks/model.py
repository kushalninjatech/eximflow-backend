"""Inputs and outputs of the check engine.

The field matrix is `{field_key: {source: SourceValue}}`. A source is a document type code
(`CI`, `BL_DRAFT`), `MASTER`, `BOOKING`, `LC` or `PRESENTATION`, optionally with `#<suffix>` to
tell two documents of one type apart (`COA#2`).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.rules_constants import CheckOperator, Severity

FieldKey = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$", max_length=80)
]
SourceKey = Annotated[
    str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}(#[A-Za-z0-9_-]{1,40})?$")
]
SourceType = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")]
RuleKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_][a-z0-9_.-]{1,99}$")]

# What a field can hold. Equipment is a {type: count} mapping, container lists are lists.
FieldData = bool | int | Decimal | str | list[str] | dict[str, int]
JsonValue = bool | int | str | list[str] | dict[str, int] | None


def source_type(source: str) -> str:
    return source.split("#", 1)[0]


class SourceValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: FieldData | None = None
    document_id: uuid.UUID | None = None
    # Where the value was read: "page 1, box 3", a quoted span, or a master-data path.
    evidence_ref: Annotated[str, Field(max_length=500)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _shorthand(cls, data: object) -> object:
        """`"CI": "5205.23"` is short for `"CI": {"value": "5205.23"}`."""
        if isinstance(data, dict) and (
            set(data) <= {"value", "document_id", "evidence_ref"} and data
        ):
            return data
        return {"value": data}

    @property
    def is_empty(self) -> bool:
        v = self.value
        return (
            v is None
            or (isinstance(v, str | list | dict) and len(v) == 0)
            or (isinstance(v, str) and not v.strip())
        )


ParamValue = str | int | bool | None
FieldMatrix = dict[FieldKey, dict[SourceKey, SourceValue]]


class CheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fields: Annotated[FieldMatrix, Field(max_length=500)]
    # Documents that are part of this check even where a field is missing (for presence rules).
    # Sources that carry any field are included automatically.
    documents: list[SourceKey] = Field(default_factory=list)

    def present_sources(self) -> set[str]:
        out = set(self.documents)
        for by_source in self.fields.values():
            out.update(by_source)
        return out


# ---------------------------------------------------------------- operator params

TextNormalizer = Literal[
    "trim",
    "upper",
    "upper_strip_space",
    "alnum_upper",
    "digits_only",
    "date",
    "hs_code",
    "un_number",
    "hazard_class",
    "container",
]


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExactParams(_Params):
    normalizer: TextNormalizer = "upper_strip_space"
    # Compare only up to the shorter value (HS-6 vs a national 8-digit code), at least this long.
    prefix_match: bool = False
    min_prefix: Annotated[int, Field(ge=1, le=20)] = 6


class NormalizedTextParams(_Params):
    drop_legal_form: bool = False


class FuzzyTextParams(_Params):
    min_similarity: Annotated[Decimal, Field(ge=0, le=1)] = Decimal("0.8")


class NumericToleranceParams(_Params):
    tolerance_abs: Annotated[Decimal, Field(ge=0)] = Decimal(0)
    tolerance_pct: Annotated[Decimal, Field(ge=0, le=100)] = Decimal(0)


class AsSetParams(_Params):
    normalizer: Literal["container", "upper_strip_space", "text"] = "upper_strip_space"


class DateOrderParams(_Params):
    other_field: FieldKey
    relation: Literal["<", "<=", "==", ">=", ">"] = "<="
    # None: compare inside each source; otherwise against this source's value of other_field.
    other_source: SourceType | None = None


class PresenceParams(_Params):
    # Only require the field where this source (usually MASTER) has a value for it.
    only_if_present_in: SourceType | None = None


LcTerm = Literal[
    "amount_within_tolerance",
    "currency",
    "latest_shipment",
    "port_of_loading",
    "port_of_discharge",
    "presentation_period",
    "expiry",
    "clean",
    "partial_shipments",
    "transhipment",
    "goods_correspond",
    "lc_number",
]
# What an invoice that deducts an advance received says is still due (ADR 0121). The LC amount
# check compares it, not the invoice total: ISBP 745 lets an invoice show a deduction for an
# advance payment, and the amount drawn is what must stay within the credit.
AMOUNT_DUE_FIELD = "invoice.amount_due"

LC_TAG: dict[str, str] = {
    "amount_within_tolerance": "32B/39A",
    "currency": "32B",
    "latest_shipment": "44C",
    "port_of_loading": "44E",
    "port_of_discharge": "44F",
    "presentation_period": "48",
    "expiry": "31D",
    "clean": "46A",
    "partial_shipments": "43P",
    "transhipment": "43T",
    "goods_correspond": "45A",
    "lc_number": "20",
}


class LcTermParams(_Params):
    term: LcTerm


class ConsistencyParams(_Params):
    kind: Literal["gte", "lte", "equipment_matches", "count_matches"]
    other_field: FieldKey | None = None
    # Where the other value lives; None means the same source as the checked value.
    other_source: SourceType | None = None

    @model_validator(mode="after")
    def _needs_other_field(self) -> Self:
        if self.kind in {"gte", "lte", "count_matches"} and self.other_field is None:
            raise ValueError(f"consistency '{self.kind}' needs other_field")
        return self


PARAMS: dict[CheckOperator, type[_Params]] = {
    CheckOperator.EXACT: ExactParams,
    CheckOperator.NORMALIZED_TEXT: NormalizedTextParams,
    CheckOperator.FUZZY_TEXT: FuzzyTextParams,
    CheckOperator.NUMERIC_TOLERANCE: NumericToleranceParams,
    CheckOperator.AS_SET: AsSetParams,
    CheckOperator.DATE_ORDER: DateOrderParams,
    CheckOperator.PRESENCE: PresenceParams,
    CheckOperator.LC_TERM: LcTermParams,
    CheckOperator.CONSISTENCY: ConsistencyParams,
}


class CheckRuleSpec(BaseModel):
    """One deterministic check. `sources` order matters: the first source with a value is the
    reference the others are compared to (put MASTER first)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_key: RuleKey
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    field_key: FieldKey
    sources: Annotated[list[SourceType], Field(min_length=1, max_length=30)]
    operator: CheckOperator
    params: dict[str, ParamValue] = Field(default_factory=dict)
    only_when_lc: bool = False
    severity: Severity = Severity.BLOCKING
    reference: Annotated[str, Field(max_length=200)] | None = None
    is_active: bool = True

    @field_validator("sources")
    @classmethod
    def _distinct(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("sources must be distinct")
        return v

    @model_validator(mode="after")
    def _params_fit_operator(self) -> Self:
        typed = PARAMS[self.operator].model_validate(self.params)
        # Store the validated, defaulted form so equal rules compare equal.
        object.__setattr__(self, "params", typed.model_dump(mode="json"))
        if self.operator is CheckOperator.LC_TERM and not self.only_when_lc:
            raise ValueError("lc_term rules must set only_when_lc")
        return self

    def typed_params(self) -> _Params:
        return PARAMS[self.operator].model_validate(self.params)


# ---------------------------------------------------------------- output


class EvidenceSource(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    document_id: uuid.UUID | None = None
    value: JsonValue = None
    evidence_ref: str | None = None
    role: Literal["reference", "subject", "lc"] = "subject"


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_key: str
    rule_name: str
    field_key: str
    operator: CheckOperator
    severity: Severity
    reference: str | None
    subject_source: str | None
    sources: list[EvidenceSource]
    explanation: str
    suggested_fix: str | None
    fingerprint: str


class CheckContext(BaseModel):
    """Everything beyond the matrix a check may need. `as_of` is passed in, never read."""

    model_config = ConfigDict(frozen=True)

    as_of: date
