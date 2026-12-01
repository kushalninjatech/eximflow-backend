"""UN Security Council Consolidated List, XML.

Verified 2026-12-01 on https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list, the
file and its XSD (https://scsanctions.un.org/sc-sanctions.xsd):

- `GET https://scsanctions.un.org/resources/xml/en/consolidated.xml` answers 302 to a signed link
  valid for an hour (followed, never stored). No login.
- Root `<CONSOLIDATED_LIST dateGenerated="…">` (regenerated daily) with `INDIVIDUALS/INDIVIDUAL` and
  `ENTITIES/ENTITY`: `DATAID`, `VERSIONNUM`, `FIRST_NAME` (an entity's whole name),
  `SECOND_NAME`..`FOURTH_NAME`, `UN_LIST_TYPE`, `REFERENCE_NUMBER` (QDi.123), `LISTED_ON`,
  `NAME_ORIGINAL_SCRIPT`, `NATIONALITY/VALUE`, `INDIVIDUAL_ALIAS`/`ENTITY_ALIAS` (`QUALITY`:
  Good/Low for people, a.k.a./f.k.a. for entities; `ALIAS_NAME`), `INDIVIDUAL_ADDRESS`/
  `ENTITY_ADDRESS/COUNTRY`, `INDIVIDUAL_DATE_OF_BIRTH` (`DATE`, `YEAR` or `FROM_YEAR`+`TO_YEAR`),
  `COMMENTS1`, `DELISTED_ON`.
- Licence: UN terms of use allow personal, non-commercial use; reuse needs written permission.
  TODO(verify): permission for commercial screening. Off by default (`SCREENING_LISTS`).
"""

from __future__ import annotations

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
    parse_datetime,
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

URL: Final = LISTS[ScreeningListCode.UN_SC].source_url


def _birth_dates(elem: Element) -> list[str]:
    out: list[str] = []
    for dob in elem.findall("INDIVIDUAL_DATE_OF_BIRTH"):
        if text := child_text(dob, "DATE"):
            out.append(text[:10])
        elif text := child_text(dob, "YEAR"):
            out.append(text)
        else:
            lo, hi = child_text(dob, "FROM_YEAR"), child_text(dob, "TO_YEAR")
            if lo or hi:
                out.append(f"{lo or '?'}-{hi or '?'}")
    return out


def _entry(elem: Element, *, individual: bool) -> ListEntry | None:
    if child_text(elem, "DELISTED_ON"):
        return None
    parts = (
        ["FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME"] if individual else ["FIRST_NAME"]
    )
    primary = name_text(" ".join(t for p in parts if (t := child_text(elem, p))))
    ref = child_text(elem, "REFERENCE_NUMBER") or child_text(elem, "DATAID")
    if not primary or not ref:
        return None
    names = [ListName(primary)]
    alias_tag = "INDIVIDUAL_ALIAS" if individual else "ENTITY_ALIAS"
    for alias in elem.findall(alias_tag):
        text = name_text(child_text(alias, "ALIAS_NAME"))
        if not text:
            continue
        quality = (child_text(alias, "QUALITY") or "").casefold()
        kind = ListNameKind.FORMER if quality.startswith("f.k.a") else ListNameKind.ALIAS
        strength = AliasStrength.WEAK if quality == "low" else AliasStrength.STRONG
        names.append(ListName(text, kind, strength))
    if script := name_text(child_text(elem, "NAME_ORIGINAL_SCRIPT")):
        names.append(ListName(script, ListNameKind.ORIGINAL_SCRIPT))
    address_tag = "INDIVIDUAL_ADDRESS" if individual else "ENTITY_ADDRESS"
    countries = all_text(elem, "NATIONALITY/VALUE") + all_text(elem, f"{address_tag}/COUNTRY")
    list_type = child_text(elem, "UN_LIST_TYPE")
    return ListEntry(
        source_ref=ref[:100],
        entity_type=ListEntityType.INDIVIDUAL if individual else ListEntityType.ENTITY,
        names=tuple(names),
        sub_list=list_type,
        programmes=unique([list_type] if list_type else []),
        countries=unique(countries),
        birth_dates=unique(_birth_dates(elem)) if individual else (),
        listed_on=parse_date(child_text(elem, "LISTED_ON")),
        remarks=remarks_text(child_text(elem, "COMMENTS1")),
    )


class UnSecurityCouncilList:
    code = ScreeningListCode.UN_SC

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        generated: str | None = None
        entries: list[ListEntry] = []
        for event, elem, depth in stream(fetched.content):
            if event == "start" and depth == 0:
                if elem.tag != "CONSOLIDATED_LIST":
                    raise ListFormatError(f"UN list: unexpected root {elem.tag!r}")
                generated = elem.get("dateGenerated")
            if event != "end" or depth != 2:
                continue
            if elem.tag in ("INDIVIDUAL", "ENTITY"):
                if entry := _entry(elem, individual=elem.tag == "INDIVIDUAL"):
                    entries.append(entry)
                elem.clear()
        if generated is None:
            raise ListFormatError("UN list: no dateGenerated")
        published = parse_datetime(generated)
        return ListSnapshot(
            list_code=self.code,
            version_label=generated[:100],
            published_at=published,
            source_url=fetched.url,
            entries=tuple(entries),
        )
