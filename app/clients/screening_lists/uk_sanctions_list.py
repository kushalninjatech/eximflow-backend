"""UK Sanctions List (FCDO), XML.

Verified 2026-12-01 on https://www.gov.uk/government/publications/the-uk-sanctions-list (the only
UK source since 28 January 2026; OFSI's consolidated list closed that day) and the file with its
XSD (SanctionsListSchema-4.33.3):

- `GET https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.xml`, static, no login.
- Root `<Designations>` (no namespace, no attributes); first child `<DateGenerated>` (dd/mm/yyyy);
  then `<Designation>`: `LastUpdated`, `DateDesignated` (dd/mm/yyyy), `UniqueID` (the id to use;
  new designations have no `OFSIGroupID`), `Names/Name/{Name1..Name6, NameType, AliasStrength}`
  (Name6 is the surname or the entity's whole name), `NonLatinNames/NonLatinName/
  NameNonLatinScript`, `RegimeName`, `IndividualEntityShip` (Individual/Entity/Ship),
  `DesignationSource`, `Addresses/Address/AddressCountry` (a name, not a code),
  `IndividualDetails/Individual/{DOBs/DOB, Nationalities/Nationality}`.
- `NameType` spelling varies ("Primary Name", "Primary name variation", "Alias", "ALias"): compared
  case-insensitively. `AliasStrength` is "Good quality a.k.a" or "Low quality a.k.a" (weak).
- Licence: Open Government Licence v3.0 (gov.uk). TODO(verify): the files carry no licence text of
  their own and the XSD has a stricter notice; confirm the OGL covers the downloads.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final
from xml.etree.ElementTree import Element

from app.clients.screening_lists.base import (
    FetchedList,
    ListEntry,
    ListFormatError,
    ListName,
    ListSnapshot,
)
from app.clients.screening_lists.http import download
from app.clients.screening_lists.parsing import (
    all_text,
    child_text,
    name_text,
    parse_date,
    remarks_text,
    stream,
    unique,
)
from app.core.screening_constants import (
    LISTS,
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)

URL: Final = LISTS[ScreeningListCode.UK_SL].source_url
_TYPES: Final = {
    "individual": ListEntityType.INDIVIDUAL,
    "entity": ListEntityType.ENTITY,
    "ship": ListEntityType.VESSEL,
}


def _name(elem: Element) -> str | None:
    parts = [child_text(elem, f"Name{i}") for i in range(1, 7)]
    return name_text(" ".join(p for p in parts if p))


def _names(designation: Element) -> list[ListName]:
    out: list[ListName] = []
    for n in designation.findall("Names/Name"):
        text = _name(n)
        if not text:
            continue
        kind_text = (child_text(n, "NameType") or "").casefold()
        strength_text = (child_text(n, "AliasStrength") or "").casefold()
        if kind_text == "primary name":
            out.append(ListName(text))
            continue
        weak = strength_text.startswith("low")
        out.append(
            ListName(
                text,
                ListNameKind.ALIAS,
                AliasStrength.WEAK if weak else AliasStrength.STRONG,
            )
        )
    for script in all_text(designation, "NonLatinNames/NonLatinName/NameNonLatinScript"):
        if text := name_text(script):
            out.append(ListName(text, ListNameKind.ORIGINAL_SCRIPT))
    # A designation whose only names are variations still needs a primary one.
    if out and not any(n.kind is ListNameKind.PRIMARY for n in out):
        out[0] = ListName(out[0].name)
    return out


def _entry(d: Element) -> ListEntry | None:
    ref = child_text(d, "UniqueID")
    names = _names(d)
    if not ref or not names:
        return None
    kind = (child_text(d, "IndividualEntityShip") or "").casefold()
    countries = all_text(d, "Addresses/Address/AddressCountry")
    countries += all_text(d, "IndividualDetails/Individual/Nationalities/Nationality")
    regime = child_text(d, "RegimeName")
    return ListEntry(
        source_ref=ref[:100],
        entity_type=_TYPES.get(kind, ListEntityType.UNKNOWN),
        names=tuple(names),
        sub_list=child_text(d, "DesignationSource"),
        programmes=unique([regime] if regime else []),
        countries=unique(countries),
        birth_dates=unique(all_text(d, "IndividualDetails/Individual/DOBs/DOB")),
        listed_on=parse_date(child_text(d, "DateDesignated")),
        remarks=remarks_text(child_text(d, "OtherInformation")),
    )


class UkSanctionsList:
    code = ScreeningListCode.UK_SL

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        generated: str | None = None
        entries: list[ListEntry] = []
        root_seen = False
        for event, elem, depth in stream(fetched.content):
            if event == "start" and depth == 0:
                if elem.tag != "Designations":
                    raise ListFormatError(f"UK list: unexpected root {elem.tag!r}")
                root_seen = True
            if event != "end" or depth != 1:
                continue
            if elem.tag == "DateGenerated":
                generated = (elem.text or "").strip()
            elif elem.tag == "Designation" and (entry := _entry(elem)):
                entries.append(entry)
            elem.clear()
        if not root_seen:
            raise ListFormatError("UK list: empty document")
        day = parse_date(generated)
        return ListSnapshot(
            list_code=self.code,
            version_label=day.isoformat() if day else (generated or "undated"),
            published_at=datetime(day.year, day.month, day.day, tzinfo=UTC)
            if day
            else fetched.last_modified,
            source_url=fetched.url,
            entries=tuple(entries),
        )
