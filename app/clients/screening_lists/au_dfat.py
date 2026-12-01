"""Australian Sanctions Consolidated List (DFAT, Australian Sanctions Office), XLSX.

Verified 2026-12-02 on https://www.dfat.gov.au (consolidated list page, the 6 Nov 2025 notice
"Improved consolidated list" and the copyright page) and the file itself:

- `GET https://www.dfat.gov.au/sites/default/files/Australian_Sanctions_Consolidated_List.xlsx`, no
  login, XLSX only (the old `regulation8_consolidated.xls(x)` names are gone or stale).
- One sheet, `Consolidated List`, headers in row 1: `Reference`, `Name of Individual or Entity`,
  `Type` (Individual/Entity/Vessel), `Name Type` (Primary Name/Alias/Original Script),
  `Alias Strength` (Strong/Weak), `Date of Birth`, `Place of Birth`, `Citizenship`, `Address`,
  `Additional Information`, `Listing Information`, `IMO Number`, `Committees`, `Control Date`, and
  one boolean column per measure.
- `Reference` is a number on the primary row and `1000a`, `1000b`… `1000aa` on its alias rows:
  rows are grouped by the leading digits.
- `Control Date` is when a row last changed; the edition is the file's own modified time
  (`docProps/core.xml`), else the latest control date.
- Licence: Creative Commons Attribution 4.0 (dfat.gov.au copyright page); attribution "Department
  of Foreign Affairs and Trade website - www.dfat.gov.au".
"""

from __future__ import annotations

import io
import re
from datetime import UTC, date, datetime
from typing import Final

from openpyxl import load_workbook

from app.clients.screening_lists.base import (
    FetchedList,
    ListEntry,
    ListFormatError,
    ListName,
    ListSnapshot,
)
from app.clients.screening_lists.http import download
from app.clients.screening_lists.parsing import clean, name_text, remarks_text, unique
from app.core.screening_constants import (
    LISTS,
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)

URL: Final = LISTS[ScreeningListCode.AU_DFAT].source_url
SHEET: Final = "Consolidated List"
REQUIRED: Final = ("Reference", "Name of Individual or Entity", "Type", "Name Type")
_REF = re.compile(r"^\s*(\d+)")
_TYPES: Final = {
    "individual": ListEntityType.INDIVIDUAL,
    "entity": ListEntityType.ENTITY,
    "vessel": ListEntityType.VESSEL,
}
_KINDS: Final = {
    "primary name": ListNameKind.PRIMARY,
    "alias": ListNameKind.ALIAS,
    "original script": ListNameKind.ORIGINAL_SCRIPT,
}

type Cell = object  # openpyxl returns many cell types; only a few matter here


def _text(value: Cell) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return clean(str(value))


class _Group:
    def __init__(self, ref: str) -> None:
        self.ref = ref
        self.names: list[ListName] = []
        self.entity_type = ListEntityType.UNKNOWN
        self.countries: list[str] = []
        self.births: list[str] = []
        self.programmes: list[str] = []
        self.remarks: str | None = None

    def entry(self) -> ListEntry | None:
        if not self.names:
            return None
        names = list(self.names)
        if not any(n.kind is ListNameKind.PRIMARY for n in names):
            names[0] = ListName(names[0].name)
        return ListEntry(
            source_ref=self.ref,
            entity_type=self.entity_type,
            names=tuple(names),
            programmes=unique(self.programmes),
            countries=unique(self.countries),
            birth_dates=unique(self.births),
            remarks=self.remarks,
        )


class AustraliaConsolidatedList:
    code = ScreeningListCode.AU_DFAT

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        try:
            book = load_workbook(io.BytesIO(fetched.content), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises zip, XML and key errors for a bad file
            raise ListFormatError(
                f"Australia list: unreadable XLSX ({type(exc).__name__})"
            ) from exc
        try:
            sheet = book[SHEET] if SHEET in book.sheetnames else book.worksheets[0]
            rows = sheet.iter_rows(values_only=True)
            header = [_text(c) or "" for c in next(rows, ())]
            missing = [h for h in REQUIRED if h not in header]
            if missing:
                raise ListFormatError(f"Australia list: missing columns {missing}")
            col = {h: i for i, h in enumerate(header)}
            groups: dict[str, _Group] = {}
            latest: date | None = None
            for row in rows:
                cells: list[Cell] = list(row)

                def get(name: str, cells: list[Cell] = cells) -> Cell:
                    i = col.get(name)
                    return cells[i] if i is not None and i < len(cells) else None

                m = _REF.match(_text(get("Reference")) or "")
                name = name_text(_text(get("Name of Individual or Entity")))
                if m is None or name is None:
                    continue
                group = groups.setdefault(m[1], _Group(m[1]))
                kind = _KINDS.get((_text(get("Name Type")) or "").casefold(), ListNameKind.ALIAS)
                weak = (_text(get("Alias Strength")) or "").casefold() == "weak"
                group.names.append(
                    ListName(name, kind, AliasStrength.WEAK if weak else AliasStrength.STRONG)
                )
                entity_type = _TYPES.get((_text(get("Type")) or "").casefold())
                if entity_type is not None:
                    group.entity_type = entity_type
                for value, target in (
                    (get("Citizenship"), group.countries),
                    (get("Date of Birth"), group.births),
                    (get("Committees"), group.programmes),
                ):
                    if text := _text(value):
                        target.append(text)
                if kind is ListNameKind.PRIMARY:
                    group.remarks = remarks_text(_text(get("Additional Information")))
                control = get("Control Date")
                if isinstance(control, datetime | date):
                    day = control.date() if isinstance(control, datetime) else control
                    latest = day if latest is None or day > latest else latest
            modified = book.properties.modified
        finally:
            book.close()
        entries = [e for g in groups.values() if (e := g.entry())]
        published = modified.replace(tzinfo=UTC) if modified and not modified.tzinfo else modified
        if published is not None:
            label = published.isoformat()
        elif latest is not None:
            label = f"controlled to {latest.isoformat()}"
        else:
            label = fetched.fetched_at.isoformat()
        return ListSnapshot(
            list_code=self.code,
            version_label=label,
            published_at=published or fetched.last_modified,
            source_url=fetched.url,
            entries=tuple(entries),
        )
