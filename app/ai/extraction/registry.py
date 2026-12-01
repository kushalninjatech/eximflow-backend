"""The canonical field registry and document type catalogue as the extraction workflow sees them.

The rows live in `canonical_fields` / `document_types` (ADR 0031); services load them and hand
these plain value objects to the workflow, so the workflow itself never touches the database.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from app.core.document_constants import OTHER_DOCUMENT_TYPE, FieldDataType, FieldNormalizer

ROW_TABLES: dict[str, str] = {"line": "line.", "equipment": "equipment."}
# Payment advices carry the account the money went to: read without bank-detail redaction.
PAYMENT_TYPES = frozenset({"PAYMENT_ADVICE"})


@dataclass(frozen=True, slots=True)
class FieldSpec:
    key: str
    label: str
    data_type: FieldDataType
    normalizer: FieldNormalizer | None = None
    is_row_field: bool = False
    is_high_stakes: bool = False
    is_sensitive: bool = False

    @property
    def table(self) -> str | None:
        if not self.is_row_field:
            return None
        for table, prefix in ROW_TABLES.items():
            if self.key.startswith(prefix):
                return table
        return None


@dataclass(frozen=True, slots=True)
class TypeSpec:
    code: str
    name: str
    expected_fields: tuple[str, ...]


@dataclass(frozen=True)
class FieldRegistry:
    fields: Mapping[str, FieldSpec]
    types: Mapping[str, TypeSpec]
    _sorted_types: tuple[str, ...] = field(default=())

    @classmethod
    def build(cls, fields: Iterable[FieldSpec], types: Iterable[TypeSpec]) -> FieldRegistry:
        f = {s.key: s for s in fields}
        t = {s.code: s for s in types}
        return cls(f, t, tuple(sorted(t)))

    def type_spec(self, code: str) -> TypeSpec | None:
        return self.types.get(code)

    def fields_for(self, type_code: str) -> list[FieldSpec]:
        spec = self.types.get(type_code)
        if spec is None:
            return []
        return [self.fields[k] for k in spec.expected_fields if k in self.fields]

    def extractable_types(self) -> list[TypeSpec]:
        return [
            self.types[c]
            for c in self._sorted_types
            if c != OTHER_DOCUMENT_TYPE and self.types[c].expected_fields
        ]

    # ---------------------------------------------------------------- trusted prompt variables

    def type_list(self) -> str:
        lines = [f"- {t.code}: {t.name}" for t in self.extractable_types()]
        lines.append(f"- {OTHER_DOCUMENT_TYPE}: Other document")
        return "\n".join(lines)

    def field_list(self, specs: Iterable[FieldSpec]) -> str:
        lines = []
        for s in specs:
            where = f" (table `{s.table}`)" if s.table else ""
            lines.append(f"- {s.key}: {s.label}{where}")
        return "\n".join(lines)

    def type_label(self, code: str) -> str:
        spec = self.types.get(code)
        return f"{spec.name} ({code})" if spec else code
