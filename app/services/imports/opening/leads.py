"""`leads`: buyer leads exported from a marketplace (or any CSV) become enquiries (ticket #316).

Each valid row makes the same enquiry the public intake makes: no customer, the lead block stored
as untrusted data, `source_channel` from its lead source (`marketplace` when the row names none).
A row repeating a lead (the same source and lead reference, both rows without a source and the
same lead reference, or the same email and product text within 14 days, in the workspace or
earlier in the file) is a duplicate pointing at that enquiry.

Two deliberate departures from the intake URL (recorded in the PR for the orchestrator): the
import never increments the enquiry's `lead_duplicates`, since confirming an import decides its
DUPLICATE rows again (`commit_rows`) and counting there would not be idempotent; and it raises no
`lead.received` notification, since the importing member is the actor and already sees the rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.core import clock
from app.core.integration_constants import ImportField, ImportKind
from app.core.order_constants import LeadField
from app.repositories.lead_source import LeadKey
from app.services.imports.importers import Values, _Importer
from app.services.imports.kinds import spec_for
from app.services.imports.values import RowError, row_error
from app.services.lead_intake_service import (
    SourceRef,
    clean,
    email_ok,
    find_match,
)

F = ImportField
# The key of a row of the file that isn't a record yet.
NO_RECORD = uuid.UUID(int=0)

# Import column -> lead field.
COLUMNS: dict[ImportField, LeadField] = {
    F.LEAD_REFERENCE: LeadField.SOURCE_REF,
    F.CONTACT_NAME: LeadField.CONTACT_NAME,
    F.LEGAL_NAME: LeadField.COMPANY,
    F.EMAIL: LeadField.EMAIL,
    F.PHONE: LeadField.PHONE,
    F.COUNTRY: LeadField.COUNTRY,
    F.NAME: LeadField.PRODUCT,
    F.QUANTITY: LeadField.QUANTITY,
    F.MESSAGE: LeadField.MESSAGE,
}


class LeadTarget(Protocol):
    """Where lead rows go: `LeadEnquiries` on the import's session."""

    async def sources(self) -> list[SourceRef]: ...

    async def keys(self) -> list[LeadKey]: ...

    async def create_from_import(
        self, source: SourceRef | None, values: Mapping[LeadField, str]
    ) -> uuid.UUID: ...


@dataclass
class LeadRow:
    values: dict[LeadField, str] = field(default_factory=dict)
    source: SourceRef | None = None
    errors: list[RowError] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LeadImportKey:
    """A lead the file or the workspace already has (`DedupeKey`)."""

    key: LeadKey
    row: int | None = None
    ref: str | None = None

    @property
    def id(self) -> uuid.UUID | None:
        return None if self.row is not None else self.key.requirement_id

    @property
    def label(self) -> str:
        return self.ref or "an enquiry from a lead"


LeadTargetFactory = Callable[[], Awaitable[LeadTarget]]


class LeadImporter(_Importer[LeadRow, LeadImportKey]):
    def __init__(self, target: LeadTargetFactory | None) -> None:
        super().__init__(spec_for(ImportKind.LEADS))
        self._factory = target
        self._target: LeadTarget | None = None
        self._sources: dict[str, SourceRef] = {}
        self._now: datetime = clock.now()

    async def load(self) -> None:
        self._now = clock.now()
        if self._factory is None:
            return
        self._target = await self._factory()
        self._sources = {s.name.strip().casefold(): s for s in await self._target.sources()}
        self._keys = [LeadImportKey(k) for k in await self._target.keys()]

    def check(self, values: Values) -> LeadRow:
        row = LeadRow()
        name = (values.get(F.LEAD_SOURCE) or "").strip()
        if name:
            row.source = self._sources.get(name.casefold())
            if row.source is None:
                row.errors.append(row_error(F.LEAD_SOURCE, "lead_source_unknown", value=name))
        for column, lead_field in COLUMNS.items():
            value = clean(lead_field, values.get(column))
            if value is not None:
                row.values[lead_field] = value
        email = row.values.get(LeadField.EMAIL)
        if email is not None and not email_ok(email):
            row.errors.append(row_error(F.EMAIL, "lead_email_invalid", value=email))
        if LeadField.EMAIL not in row.values and LeadField.PHONE not in row.values:
            row.errors.append(row_error(F.EMAIL, "required"))
        return row

    def errors(self, row: LeadRow) -> list[RowError]:
        return row.errors

    def key(
        self, row: LeadRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> LeadImportKey:
        v = row.values
        return LeadImportKey(
            LeadKey(
                requirement_id=entity_id or NO_RECORD,
                lead_source_id=row.source.id if row.source else None,
                source_ref=v.get(LeadField.SOURCE_REF),
                email=v.get(LeadField.EMAIL),
                product=v.get(LeadField.PRODUCT),
                received_at=self._now,
            ),
            row=row_number,
            ref=v.get(LeadField.SOURCE_REF),
        )

    def find(self, key: LeadImportKey) -> tuple[LeadImportKey, str] | None:
        values = {
            f: value
            for f, value in (
                (LeadField.SOURCE_REF, key.key.source_ref),
                (LeadField.EMAIL, key.key.email),
                (LeadField.PRODUCT, key.key.product),
            )
            if value
        }
        by_key = {id(k.key): k for k in self._keys}
        found = find_match(
            (k.key for k in self._keys),
            source_id=key.key.lead_source_id,
            values=values,
            now=self._now,
        )
        if found is None:
            return None
        matched, reason = found
        return by_key[id(matched)], f"lead_{reason}"

    async def create(self, row: LeadRow) -> uuid.UUID:
        if self._target is None:  # pragma: no cover - wiring error
            raise RuntimeError("the leads import is not wired")
        return await self._target.create_from_import(row.source, row.values)
