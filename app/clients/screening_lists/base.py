"""Sanctions and denied-party list sources (ADR 0004, ADR 0234). Vendor-free.

Each official list sits behind `ScreeningListSource`: `fetch` downloads the publisher's file
(network; workers only, never a request handler) and `parse` turns it into a `ListSnapshot` (pure,
so adapters are tested from recorded fixture files without a network). Adapters only translate the
publisher's vocabulary into ours; normalisation and matching happen in the screening service, the
same way for every list.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Protocol

from app.core.screening_constants import (
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)


class ScreeningListError(Exception):
    """Fetching or reading a list failed. Messages are safe to log (no tokens, no content)."""

    retryable: bool = True


class ListFormatError(ScreeningListError):
    """The file isn't what the adapter expects (the publisher changed the format): retrying the
    same file won't help, a person must look."""

    retryable = False


@dataclass(frozen=True, slots=True)
class ListName:
    name: str
    kind: ListNameKind = ListNameKind.PRIMARY
    strength: AliasStrength = AliasStrength.STRONG


@dataclass(frozen=True, slots=True)
class ListEntry:
    """One listed person, entity, vessel or aircraft, as the publisher describes it."""

    # The publisher's own id (UK Unique ID, UN reference number, EU logical id, ...).
    source_ref: str
    entity_type: ListEntityType
    names: tuple[ListName, ...]
    # A list inside the list: the CSL source (SDN, Entity List...), the UN committee list.
    sub_list: str | None = None
    # Sanctions programmes or regimes, as the publisher names them.
    programmes: tuple[str, ...] = ()
    # Nationalities, citizenships and address countries (ISO codes where the list has them).
    countries: tuple[str, ...] = ()
    birth_dates: tuple[str, ...] = ()
    listed_on: date | None = None
    remarks: str | None = None

    @property
    def primary_name(self) -> str:
        for n in self.names:
            if n.kind is ListNameKind.PRIMARY:
                return n.name
        return self.names[0].name if self.names else self.source_ref

    def fingerprint(self) -> str:
        """Changes when anything a reviewer decided on changes (names, type, countries)."""
        payload = {
            "type": self.entity_type.value,
            "names": sorted((n.name, n.kind.value, n.strength.value) for n in self.names),
            "countries": sorted(self.countries),
            "birth_dates": sorted(self.birth_dates),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class ListSnapshot:
    list_code: ScreeningListCode
    # What the publisher calls this edition (a generation date, a file id); shown with results.
    version_label: str
    published_at: datetime | None
    source_url: str
    entries: tuple[ListEntry, ...] = field(default_factory=tuple)

    def content_hash(self) -> str:
        """Hash of the entries only, order-free: a file regenerated with the same content (a new
        generation timestamp) is the same version (ADR 0234 §2)."""
        digest = hashlib.sha256()
        for entry in sorted(self.entries, key=lambda e: e.source_ref):
            row = asdict(entry)
            row["names"] = sorted((n.name, n.kind.value, n.strength.value) for n in entry.names)
            row["listed_on"] = entry.listed_on.isoformat() if entry.listed_on else None
            digest.update(json.dumps(row, sort_keys=True, default=str).encode())
            digest.update(b"\n")
        return digest.hexdigest()


@dataclass(frozen=True)
class FetchedList:
    content: bytes
    url: str
    fetched_at: datetime
    etag: str | None = None
    last_modified: datetime | None = None


class ScreeningListSource(Protocol):
    code: ScreeningListCode

    async def fetch(self) -> FetchedList:
        """Download the publisher's current file. Raises `ScreeningListError`."""
        ...

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        """Read a downloaded file. Pure. Raises `ListFormatError` on an unexpected format."""
        ...
