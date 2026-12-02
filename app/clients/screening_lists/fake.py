"""A synthetic screening list for development and tests (ADR 0004): invented names only, never a
real listing. `fetch` serves the entries it was given as JSON; `parse` reads that JSON back, so the
whole ingestion path runs without a network."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.clients.screening_lists.base import (
    FetchedList,
    ListEntry,
    ListFormatError,
    ListName,
    ListSnapshot,
)
from app.clients.screening_lists.parsing import parse_date, parse_datetime
from app.core import clock
from app.core.screening_constants import (
    LISTS,
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)

# What a local stack screens against when no real list is configured.
DEFAULT_ENTRIES: tuple[ListEntry, ...] = (
    ListEntry(
        source_ref="SYN-0001",
        entity_type=ListEntityType.ENTITY,
        names=(
            ListName("Zorvanthe Petrotrade LLC"),
            ListName("Zorvan Petro Trading", ListNameKind.ALIAS),
            ListName("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK),
        ),
        sub_list="SYN",
        programmes=("SYNTHETIC-1",),
        countries=("XX",),
    ),
    ListEntry(
        source_ref="SYN-0002",
        entity_type=ListEntityType.INDIVIDUAL,
        names=(
            ListName("Ivanor Petrask Sergeyev"),
            ListName("Иванор Петраск", ListNameKind.ORIGINAL_SCRIPT),
        ),
        sub_list="SYN",
        programmes=("SYNTHETIC-2",),
    ),
)


def entry_json(entry: ListEntry) -> dict[str, Any]:
    return {
        "ref": entry.source_ref,
        "type": entry.entity_type.value,
        "names": [
            {"name": n.name, "kind": n.kind.value, "strength": n.strength.value}
            for n in entry.names
        ],
        "sub_list": entry.sub_list,
        "programmes": list(entry.programmes),
        "countries": list(entry.countries),
        "birth_dates": list(entry.birth_dates),
        "listed_on": entry.listed_on.isoformat() if entry.listed_on else None,
        "remarks": entry.remarks,
    }


def _entry(raw: dict[str, Any]) -> ListEntry:
    return ListEntry(
        source_ref=str(raw["ref"]),
        entity_type=ListEntityType(raw.get("type", "unknown")),
        names=tuple(
            ListName(
                str(n["name"]),
                ListNameKind(n.get("kind", "primary")),
                AliasStrength(n.get("strength", "strong")),
            )
            for n in raw["names"]
        ),
        sub_list=raw.get("sub_list"),
        programmes=tuple(raw.get("programmes") or ()),
        countries=tuple(raw.get("countries") or ()),
        birth_dates=tuple(raw.get("birth_dates") or ()),
        listed_on=parse_date(raw.get("listed_on")),
        remarks=raw.get("remarks"),
    )


class FakeScreeningListSource:
    code = ScreeningListCode.FAKE

    def __init__(
        self,
        entries: Sequence[ListEntry] = DEFAULT_ENTRIES,
        *,
        version_label: str = "synthetic-1",
        published_at: datetime | None = None,
        code: ScreeningListCode = ScreeningListCode.FAKE,
    ) -> None:
        self.code = code
        self.entries = tuple(entries)
        self.version_label = version_label
        self.published_at = published_at
        self.fetches = 0

    async def fetch(self) -> FetchedList:
        self.fetches += 1
        body = {
            "version": self.version_label,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "entries": [entry_json(e) for e in self.entries],
        }
        return FetchedList(
            content=json.dumps(body).encode(),
            url=LISTS[ScreeningListCode.FAKE].source_url,
            fetched_at=clock.now(),
        )

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        try:
            doc = json.loads(fetched.content)
            entries = tuple(_entry(e) for e in doc["entries"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ListFormatError("fake list: bad JSON") from exc
        return ListSnapshot(
            list_code=self.code,
            version_label=str(doc.get("version") or "synthetic"),
            published_at=parse_datetime(doc.get("published_at")),
            source_url=fetched.url,
            entries=entries,
        )
