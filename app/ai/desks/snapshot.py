"""A desk's snapshot: typed facts with provenance, and the version of every record read
(ADR 0210 §4.2 step 1, ADR 0211).

A snapshot holds no free text from outside the company. Facts whose provenance is a model's
reading or another company's system (`CODED_PROVENANCES`) may carry strings only as short codes
and references (an enum value, a container number), never prose: `Fact` refuses anything else.
The snapshot hash covers facts and versions (not the time it was taken), so two turns over the
same records hash the same.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.desk_constants import (
    CODED_PROVENANCES,
    PROVENANCE_ORDER,
    DeskKey,
    Provenance,
)

# A short code or reference (an enum value, a container or BL number, a port code): no spaces,
# so no sentence, however short, can ride in on a fact read from outside the company.
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#+\-]{0,63}$")
FactKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{0,79}$")]
SubjectTypeStr = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{1,39}$")]
FactScalar = str | int | bool | Decimal | date | datetime | None
FactValue = FactScalar | list[str] | list[int]
TrustedText = Annotated[str, StringConstraints(max_length=300)]


class UntrustedTextInSnapshotError(ValueError):
    """A fact read from outside the company carried prose instead of a code."""


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    value: FactValue
    provenance: Provenance
    # The record it was read from ("shipment:<id>"), never content.
    source: Annotated[str, StringConstraints(max_length=80)] | None = None

    @model_validator(mode="after")
    def _no_outside_prose(self) -> Fact:
        if self.provenance not in CODED_PROVENANCES:
            if isinstance(self.value, str) and len(self.value) > 300:
                raise ValueError("a fact's text is at most 300 characters")
            return self
        strings: list[str] = []
        if isinstance(self.value, str):
            strings = [self.value]
        elif isinstance(self.value, list):
            strings = [v for v in self.value if isinstance(v, str)]
        for text in strings:
            if not CODE.fullmatch(text):
                raise UntrustedTextInSnapshotError(
                    f"a {self.provenance.value} fact may only carry a short code, not text"
                )
        return self


class RecordVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    subject_type: SubjectTypeStr
    subject_id: uuid.UUID
    version: Annotated[int, Field(ge=0)]


class Snapshot(BaseModel):
    """What a desk knows this turn. Built by the desk's snapshot reader (pure read)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    desk: DeskKey
    subject_type: SubjectTypeStr
    subject_id: uuid.UUID
    taken_at: AwareDatetime
    facts: dict[FactKey, Fact] = Field(default_factory=dict)
    versions: tuple[RecordVersion, ...] = ()

    @model_validator(mode="after")
    def _unique_versions(self) -> Snapshot:
        keys = [(v.subject_type, v.subject_id) for v in self.versions]
        if len(set(keys)) != len(keys):
            raise ValueError("each record's version is listed once")
        return self

    def value(self, key: str) -> FactValue:
        fact = self.facts.get(key)
        return fact.value if fact is not None else None

    def version_of(self, subject_type: str, subject_id: uuid.UUID) -> int | None:
        for v in self.versions:
            if v.subject_type == subject_type and v.subject_id == subject_id:
                return v.version
        return None

    def least_trusted(self, keys: Iterable[str]) -> Provenance:
        """The least trusted provenance among these facts (`deterministic` for none)."""
        found = [self.facts[k].provenance for k in keys if k in self.facts]
        if not found:
            return Provenance.DETERMINISTIC
        return max(found, key=PROVENANCE_ORDER.index)

    def canonical(self) -> dict[str, Any]:
        """Facts and versions as plain JSON (what is hashed and what the selector reads)."""
        return {
            "desk": self.desk.value,
            "record": {"type": self.subject_type, "id": str(self.subject_id)},
            "facts": {
                k: {"value": _jsonable(f.value), "provenance": f.provenance.value}
                for k, f in sorted(self.facts.items())
            },
            "versions": sorted(
                (
                    {"type": v.subject_type, "id": str(v.subject_id), "version": v.version}
                    for v in self.versions
                ),
                key=lambda d: (str(d["type"]), str(d["id"])),
            ),
        }

    def hash(self) -> str:
        return hashlib.sha256(canonical_json(self.canonical()).encode()).hexdigest()

    def rendered(self) -> str:
        """The facts as the selector sees them (compact JSON)."""
        return canonical_json(self.canonical())


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


def canonical_json(value: Any) -> str:
    """Stable JSON: sorted keys, no spaces, Decimals and times as strings."""
    return json.dumps(_jsonable(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fact(value: FactValue, provenance: Provenance, source: str | None = None) -> Fact:
    """Shorthand for desks' snapshot readers."""
    return Fact(value=value, provenance=provenance, source=source)
