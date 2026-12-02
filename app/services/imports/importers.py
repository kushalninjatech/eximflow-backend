"""One importer per kind: check a row's values, find its duplicate, create its record (ADR 0106).

An importer is used for one pass over an import's rows, in row order. `load` reads what already
exists (for dedupe and, for contacts, the parties rows link to); `assess` decides a row without
writing (validation, a row fix): `valid` rows are remembered so later rows of the file can
duplicate them; `commit` creates the record through the module's service (audit and events as
manual entry) and remembers it. Records are created only by `commit`.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from app.core import copy
from app.core.exceptions import AppError
from app.core.integration_constants import (
    ImportedSubject,
    ImportField,
    ImportKind,
    ImportRowStatus,
)
from app.core.logging import get_logger
from app.repositories.imports import MasterDataLookupRepository
from app.services.imports.dedupe import (
    ContactKey,
    PartyKey,
    ProductKey,
    contact_key,
    find_contact_duplicate,
    find_party_duplicate,
    find_product_duplicate,
    party_key,
)
from app.services.imports.kinds import KindSpec, spec_for
from app.services.imports.links import PartyDirectory, PartyRef
from app.services.imports.values import (
    ContactRow,
    PartyRow,
    ProductRow,
    RowError,
    check_contact,
    check_party,
    check_product,
    row_error,
)
from app.services.party_service import PartyService
from app.services.product_service import ProductService

Values = Mapping[ImportField, str]
# A savepoint around one record's creation: undone together if it raises (ADR 0106 §4).
Savepoint = Callable[[], AbstractAsyncContextManager[None]]

log = get_logger("imports")


@dataclass(frozen=True, slots=True)
class Decision:
    status: ImportRowStatus
    errors: tuple[RowError, ...] = ()
    entity_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class RowInput:
    """One row as an importer sees it: its effective values and where it stands."""

    number: int
    values: Values
    status: ImportRowStatus
    entity_id: uuid.UUID | None = None


class RecordMarker(Protocol):
    """Marks a record an open-balance import created (ADR 0112 §7)."""

    async def mark(
        self, subject: ImportedSubject, subject_id: uuid.UUID, rows: Sequence[int]
    ) -> None: ...


class Importer(Protocol):
    # Grouped kinds (ADR 0112 §2) decide rows a whole file at a time.
    grouped: bool

    async def load(self) -> None: ...

    def assess(self, values: Values, row_number: int) -> Decision: ...

    async def commit(self, values: Values, row_number: int) -> Decision: ...

    def assess_rows(self, rows: Sequence[RowInput]) -> dict[int, Decision]: ...

    async def commit_rows(
        self, rows: Sequence[RowInput], savepoint: Savepoint
    ) -> dict[int, Decision]: ...


def not_created(exc: AppError) -> Decision:
    """A record the target service refused: the row stays to fix (ADR 0106 §4)."""
    return Decision(
        ImportRowStatus.INVALID, (row_error(None, "not_created", detail=exc.safe_message),)
    )


class DedupeKey(Protocol):
    @property
    def id(self) -> uuid.UUID | None: ...

    @property
    def row(self) -> int | None: ...

    @property
    def label(self) -> str: ...


def duplicate_reason(code: str, other: DedupeKey) -> str:
    where = copy.IMPORTS["in_file_row"].format(row=other.row) if other.id is None else other.label
    return copy.IMPORT_DUPLICATE_REASONS[code].format(other=where)[:200]


class _Importer[R, K: DedupeKey](ABC):
    grouped = False

    def __init__(self, spec: KindSpec) -> None:
        self.spec = spec
        self._keys: list[K] = []

    @abstractmethod
    async def load(self) -> None: ...

    @abstractmethod
    def check(self, values: Values) -> R: ...

    @abstractmethod
    def errors(self, row: R) -> list[RowError]: ...

    @abstractmethod
    def key(self, row: R, *, entity_id: uuid.UUID | None, row_number: int | None) -> K: ...

    @abstractmethod
    def find(self, key: K) -> tuple[K, str] | None: ...

    @abstractmethod
    async def create(self, row: R) -> uuid.UUID: ...

    def parent(self, row: R) -> uuid.UUID | None:
        return None

    def _decide(self, values: Values) -> tuple[R | None, Decision | None]:
        row = self.check(values)
        errors = self.errors(row)
        if self.spec.is_example_row(values):
            errors = [row_error(self.spec.identity, "template_example"), *errors]
        if errors:
            return None, Decision(ImportRowStatus.INVALID, tuple(errors))
        return row, None

    def _duplicate(self, row: R, key: K) -> Decision | None:
        found = self.find(key)
        if found is None:
            return None
        other, code = found
        return Decision(
            ImportRowStatus.DUPLICATE,
            entity_id=other.id,
            parent_id=self.parent(row),
            reason=duplicate_reason(code, other),
        )

    def assess(self, values: Values, row_number: int) -> Decision:
        row, refused = self._decide(values)
        if row is None:
            assert refused is not None
            return refused
        key = self.key(row, entity_id=None, row_number=row_number)
        duplicate = self._duplicate(row, key)
        if duplicate is not None:
            return duplicate
        self._keys.append(key)
        self.accepted(row)
        return Decision(ImportRowStatus.VALID, parent_id=self.parent(row))

    async def commit(self, values: Values, row_number: int) -> Decision:
        row, refused = self._decide(values)
        if row is None:
            assert refused is not None
            return refused
        duplicate = self._duplicate(row, self.key(row, entity_id=None, row_number=row_number))
        if duplicate is not None:
            return duplicate
        entity_id = await self.create(row)
        await self.created(row, entity_id, row_number)
        self._keys.append(self.key(row, entity_id=entity_id, row_number=None))
        self.accepted(row)
        return Decision(ImportRowStatus.CREATED, entity_id=entity_id, parent_id=self.parent(row))

    def accepted(self, row: R) -> None:
        """A row was found valid (or created): later rows of the file see what it takes."""
        return None

    async def created(self, row: R, entity_id: uuid.UUID, row_number: int) -> None:
        """After a record was created from `row` (open balances mark it, ADR 0112 §7)."""
        return None

    def assess_rows(self, rows: Sequence[RowInput]) -> dict[int, Decision]:
        """Every row in row order (validation): created rows stay as they are."""
        return {
            r.number: self.assess(r.values, r.number)
            for r in sorted(rows, key=lambda r: r.number)
            if r.status is not ImportRowStatus.CREATED
        }

    async def commit_rows(
        self, rows: Sequence[RowInput], savepoint: Savepoint
    ) -> dict[int, Decision]:
        """Create the valid rows in row order, each in its own savepoint; duplicates are decided
        again against live data. Other rows aren't touched."""
        out: dict[int, Decision] = {}
        wanted = (ImportRowStatus.VALID, ImportRowStatus.DUPLICATE)
        for r in sorted(rows, key=lambda r: r.number):
            if r.status not in wanted:
                continue
            try:
                async with savepoint():
                    out[r.number] = await self.commit(r.values, r.number)
            except AppError as exc:
                log.info("import_row_not_created", row=r.number, error=type(exc).__name__)
                out[r.number] = not_created(exc)
        return out


class PartyImporter(_Importer[PartyRow, PartyKey]):
    def __init__(self, lookup: MasterDataLookupRepository, parties: PartyService) -> None:
        super().__init__(spec_for(ImportKind.PARTIES))
        self._lookup = lookup
        self._parties = parties

    async def load(self) -> None:
        self._keys = [
            party_key(
                id=p.id,
                legal_name=p.legal_name,
                country=p.country,
                tax_values=[str(t.get("value", "")) for t in p.tax_ids],
                domains=p.email_domains,
            )
            for p in await self._lookup.parties_for_dedupe()
        ]

    def check(self, values: Values) -> PartyRow:
        return check_party(values)

    def errors(self, row: PartyRow) -> list[RowError]:
        return (
            row.errors if row.errors or row.party is not None else [row_error(None, "row_invalid")]
        )

    def key(
        self, row: PartyRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> PartyKey:
        assert row.party is not None
        email = row.contact.email if row.contact else None
        return party_key(
            id=entity_id,
            legal_name=row.party.legal_name,
            country=row.party.country,
            tax_values=[t.value for t in row.party.tax_ids],
            domains=[*row.party.email_domains, email],
            row=row_number,
        )

    def find(self, key: PartyKey) -> tuple[PartyKey, str] | None:
        found = find_party_duplicate(key, self._keys)
        return (found.of, found.reason) if found else None

    async def create(self, row: PartyRow) -> uuid.UUID:
        assert row.party is not None
        party = await self._parties.create(row.party)
        if row.contact is not None:
            await self._parties.add_contact(party.id, row.contact)
        if row.address is not None:
            await self._parties.add_address(party.id, row.address)
        return party.id


class ProductImporter(_Importer[ProductRow, ProductKey]):
    def __init__(self, lookup: MasterDataLookupRepository, products: ProductService) -> None:
        super().__init__(spec_for(ImportKind.PRODUCTS))
        self._lookup = lookup
        self._products = products

    async def load(self) -> None:
        self._keys = [
            ProductKey(p.id, p.sku, p.name, p.hs_code)
            for p in await self._lookup.products_for_dedupe()
        ]

    def check(self, values: Values) -> ProductRow:
        return check_product(values)

    def errors(self, row: ProductRow) -> list[RowError]:
        if row.errors or row.product is not None:
            return row.errors
        return [row_error(None, "row_invalid")]

    def key(
        self, row: ProductRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> ProductKey:
        assert row.product is not None
        p = row.product
        return ProductKey(entity_id, p.sku, p.name, p.hs_code, row=row_number)

    def find(self, key: ProductKey) -> tuple[ProductKey, str] | None:
        return find_product_duplicate(key, self._keys)

    async def create(self, row: ProductRow) -> uuid.UUID:
        assert row.product is not None
        return (await self._products.create(row.product)).id


class ContactImporter(_Importer[ContactRow, ContactKey]):
    def __init__(self, lookup: MasterDataLookupRepository, parties: PartyService) -> None:
        super().__init__(spec_for(ImportKind.CONTACTS))
        self._lookup = lookup
        self._parties = parties
        self._directory = PartyDirectory(())

    async def load(self) -> None:
        self._directory = PartyDirectory(
            PartyRef(
                id=p.id,
                legal_name=p.legal_name,
                display_name=p.display_name,
                country=p.country,
                tax_ids=tuple(str(t.get("value", "")) for t in p.tax_ids),
                archived=p.archived_at is not None,
            )
            for p in await self._lookup.parties_for_links()
        )
        self._keys = [
            contact_key(
                id=c.id,
                party_id=c.party_id,
                name=c.name,
                email=c.email,
                phones=(c.phone, c.whatsapp),
            )
            for c in await self._lookup.contacts_for_dedupe()
        ]

    def check(self, values: Values) -> ContactRow:
        return check_contact(values, self._directory)

    def errors(self, row: ContactRow) -> list[RowError]:
        if row.errors or (row.contact is not None and row.link is not None):
            return row.errors
        return [row_error(None, "row_invalid")]

    def parent(self, row: ContactRow) -> uuid.UUID | None:
        return row.link.party_id if row.link else None

    def key(
        self, row: ContactRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> ContactKey:
        assert row.contact is not None
        assert row.link is not None
        c = row.contact
        return contact_key(
            id=entity_id,
            party_id=row.link.party_id,
            name=c.name,
            email=c.email,
            phones=(c.phone, c.whatsapp),
            row=row_number,
        )

    def find(self, key: ContactKey) -> tuple[ContactKey, str] | None:
        return find_contact_duplicate(key, self._keys)

    async def create(self, row: ContactRow) -> uuid.UUID:
        assert row.contact is not None
        assert row.link is not None
        return (await self._parties.add_contact(row.link.party_id, row.contact)).id
