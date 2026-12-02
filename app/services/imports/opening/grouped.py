"""Kinds whose rows are lines of a record (ADR 0112 §2): price lists, open orders, open shipments.

Rows with the same group value (list name, order number, shipment number; case and spacing
ignored) are one record, in row order. The record's own columns come from its first row; a later
row may leave them blank or repeat them, and a different value is `group_mismatch`. A group is all
or nothing: one invalid row holds back the others (`group_has_errors`), confirm creates a complete
group in one savepoint, and a group created once is never created again (a row added to it later
is `group_already_imported`).
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core import copy
from app.core.exceptions import AppError
from app.core.integration_constants import ImportedSubject, ImportRowStatus
from app.services.imports.importers import (
    Decision,
    RecordMarker,
    RowInput,
    Savepoint,
    Values,
    log,
    not_created,
)
from app.services.imports.kinds import KindSpec
from app.services.imports.opening.reader import RowReader, same_value
from app.services.imports.opening.refs import number_key
from app.services.imports.values import RowError, row_error


@dataclass
class Group:
    key: str
    value: str
    rows: list[RowInput] = field(default_factory=list)


type Lines[L] = list[tuple[int, L]]


class GroupedImporter[H, L](ABC):
    grouped = True
    # `IMPORT_DUPLICATE_REASONS` code for a group whose number or name already exists.
    duplicate_code: str = ""

    def __init__(self, spec: KindSpec, marker: RecordMarker) -> None:
        assert spec.group_by is not None
        self.spec = spec
        self.group_by = spec.group_by
        self.marker = marker

    # ---------------------------------------------------------------- per kind

    @abstractmethod
    async def load(self) -> None: ...

    @abstractmethod
    def check_header(self, reader: RowReader) -> H | None:
        """The record's own columns, read from its first row."""

    @abstractmethod
    def check_line(self, reader: RowReader, header: H | None) -> L | None:
        """One row's line (`header` is None when the first row's columns failed)."""

    def check_group(self, header: H, lines: Lines[L]) -> dict[int, list[RowError]]:
        """Problems between lines (two lines for the same product), by row number."""
        return {}

    @abstractmethod
    def existing(self, value: str) -> tuple[uuid.UUID, str] | None:
        """The live record the group value already names: id and label."""

    @abstractmethod
    async def create(self, header: H, lines: Lines[L]) -> tuple[ImportedSubject, uuid.UUID]: ...

    # ---------------------------------------------------------------- the protocol

    def assess(self, values: Values, row_number: int) -> Decision:
        """One row on its own (a group of one)."""
        decisions = self.assess_rows([RowInput(row_number, values, ImportRowStatus.PENDING)])
        return decisions[row_number]

    async def commit(self, values: Values, row_number: int) -> Decision:  # pragma: no cover
        raise TypeError("grouped kinds are committed with commit_rows")

    def assess_rows(self, rows: Sequence[RowInput]) -> dict[int, Decision]:
        groups, out = self._groups(rows)
        for group in groups:
            decisions, _ = self._assess(group)
            out.update(decisions)
        return out

    async def commit_rows(
        self, rows: Sequence[RowInput], savepoint: Savepoint
    ) -> dict[int, Decision]:
        groups, out = self._groups(rows)
        for group in groups:
            decisions, parsed = self._assess(group)
            out.update(decisions)
            if parsed is None or any(
                d.status is not ImportRowStatus.VALID for d in decisions.values()
            ):
                continue
            header, lines = parsed
            numbers = [r.number for r in group.rows]
            try:
                async with savepoint():
                    subject, entity_id = await self.create(header, lines)
                    await self.marker.mark(subject, entity_id, numbers)
            except AppError as exc:
                log.info("import_group_not_created", rows=numbers, error=type(exc).__name__)
                out.update({n: not_created(exc) for n in numbers})
                continue
            out.update({n: Decision(ImportRowStatus.CREATED, entity_id=entity_id) for n in numbers})
        return out

    # ---------------------------------------------------------------- grouping

    def _groups(self, rows: Sequence[RowInput]) -> tuple[list[Group], dict[int, Decision]]:
        groups: dict[str, Group] = {}
        loose: dict[int, Decision] = {}
        for row in sorted(rows, key=lambda r: r.number):
            value = row.values.get(self.group_by, "").strip()
            if not value:
                if row.status is not ImportRowStatus.CREATED:
                    loose[row.number] = Decision(
                        ImportRowStatus.INVALID, (row_error(self.group_by, "required"),)
                    )
                continue
            key = number_key(value)
            groups.setdefault(key, Group(key, value)).rows.append(row)
        return list(groups.values()), loose

    def _assess(self, group: Group) -> tuple[dict[int, Decision], tuple[H, Lines[L]] | None]:
        what = self.spec.group_label
        if any(r.status is ImportRowStatus.CREATED for r in group.rows):
            refused = Decision(
                ImportRowStatus.INVALID,
                (row_error(self.group_by, "group_already_imported", what=what),),
            )
            return (
                {r.number: refused for r in group.rows if r.status is not ImportRowStatus.CREATED},
                None,
            )
        first = group.rows[0]
        head = RowReader(first.values)
        header = self.check_header(head)
        errors: dict[int, list[RowError]] = {}
        lines: Lines[L] = []
        for row in group.rows:
            reader = head if row is first else RowReader(row.values)
            if row is not first:
                self._mismatches(reader, first, what)
            line = self.check_line(reader, header)
            found = list(reader.errors)
            if self.spec.is_example_row(row.values):
                found.insert(0, row_error(self.spec.identity, "template_example"))
            errors[row.number] = found
            if line is not None and not found:
                lines.append((row.number, line))
        if header is not None and not any(errors.values()):
            for number, problems in self.check_group(header, lines).items():
                errors[number].extend(problems)
        bad = [n for n, found in errors.items() if found]
        if bad:
            held = row_error(
                self.group_by, "group_has_errors", rows=", ".join(map(str, bad)), what=what
            )
            return (
                {
                    n: Decision(ImportRowStatus.INVALID, tuple(found) if found else (held,))
                    for n, found in errors.items()
                },
                None,
            )
        assert header is not None
        duplicate = self.existing(group.value)
        if duplicate is not None:
            other_id, label = duplicate
            reason = copy.IMPORT_DUPLICATE_REASONS[self.duplicate_code].format(other=label)[:200]
            same = Decision(ImportRowStatus.DUPLICATE, entity_id=other_id, reason=reason)
            return {r.number: same for r in group.rows}, None
        return {r.number: Decision(ImportRowStatus.VALID) for r in group.rows}, (header, lines)

    def _mismatches(self, reader: RowReader, first: RowInput, what: str) -> None:
        for f in sorted(self.spec.group_fields):
            value = reader.values.get(f, "").strip()
            if not value:
                continue
            original = first.values.get(f, "").strip()
            if not same_value(value, original):
                reader.fail(
                    f,
                    "group_mismatch",
                    value=value,
                    row=first.number,
                    what=what,
                    first=original or "blank",
                )
