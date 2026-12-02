"""Swiss sanctions list (SECO, SESAM), XML.

Verified 2026-12-02 on https://www.seco.admin.ch/en/searching-for-subjects-sanctions, the XSD
published there (3 Nov 2023) and the file itself:

- `GET https://www.sesam.search.admin.ch/sesam-search-web/pages/downloadXmlGesamtliste.xhtml
  ?lang=en&action=downloadXmlGesamtlisteAction`, no login (sets session cookies).
- Root `<swiss-sanctions-list list-type="whole-list" date="YYYY-MM-DD">` (the enactment date of the
  edition) with `sanctions-program` (`sanctions-set@ssid` → `program-key`), `target@ssid` and,
  last, `place@ssid` (`country@iso-code`).
- `target`: `sanctions-set-id`, one of `individual`/`entity`/`object@object-type`, then
  `modification@modification-type` (listed/amended/de-listed, with dates). The whole list still
  holds de-listed targets: a target whose latest modification is `de-listed` is skipped.
- `identity@main`: `name@name-type` (primary-name/alias/formerly-known-as) `@quality` (good/low),
  `name-part@order` with `value` and `spelling-variant@script`; `day-month-year@year/month/day`,
  `nationality/country@iso-code`, `address@place-id`.
- Licence: admin.ch terms say reproduction needs the holder's written consent; the list isn't on
  opendata.swiss. TODO(verify): SECO's permission for commercial screening. Off by default.
"""

from __future__ import annotations

from dataclasses import replace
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
    clean,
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

URL: Final = LISTS[ScreeningListCode.CH_SECO].source_url
_KINDS: Final = {
    "primary-name": ListNameKind.PRIMARY,
    "alias": ListNameKind.ALIAS,
    "formerly-known-as": ListNameKind.FORMER,
}


def _order(part: Element) -> int:
    try:
        return int(part.get("order") or 0)
    except ValueError:
        return 0


def _names(identity: Element) -> list[ListName]:
    out: list[ListName] = []
    for name in identity.findall("name"):
        parts = sorted(name.findall("name-part"), key=_order)
        text = name_text(" ".join(v for p in parts if (v := clean(p.findtext("value")))))
        if not text:
            continue
        kind = _KINDS.get(name.get("name-type") or "", ListNameKind.ALIAS)
        weak = (name.get("quality") or "").casefold() == "low"
        out.append(ListName(text, kind, AliasStrength.WEAK if weak else AliasStrength.STRONG))
        scripts: dict[str, list[str]] = {}
        for part in parts:
            for variant in part.findall("spelling-variant"):
                if (v := clean(variant.text)) is not None:
                    scripts.setdefault(variant.get("script") or "", []).append(v)
        for words in scripts.values():
            if variant_name := name_text(" ".join(words)):
                out.append(ListName(variant_name, ListNameKind.ORIGINAL_SCRIPT))
    return out


def _latest_modification(target: Element) -> Element | None:
    best: tuple[str, int] | None = None
    found: Element | None = None
    for i, mod in enumerate(target.findall("modification")):
        when = (
            mod.get("effective-date") or mod.get("publication-date") or mod.get("enactment-date")
        ) or ""
        key = (when, -i)
        if best is None or key > best:
            best, found = key, mod
    return found


class _Target:
    def __init__(self, entry: ListEntry, place_ids: list[str]) -> None:
        self.entry, self.place_ids = entry, place_ids


def _target(elem: Element, programmes: dict[str, str]) -> _Target | None:
    latest = _latest_modification(elem)
    if latest is not None and latest.get("modification-type") == "de-listed":
        return None
    ref = clean(elem.get("ssid"))
    subject = next(
        (s for tag in ("individual", "entity", "object") if (s := elem.find(tag)) is not None),
        None,
    )
    if ref is None or subject is None:
        return None
    if subject.tag == "individual":
        entity_type = ListEntityType.INDIVIDUAL
    elif subject.tag == "entity":
        entity_type = ListEntityType.ENTITY
    elif (subject.get("object-type") or "") == "vessel":
        entity_type = ListEntityType.VESSEL
    elif (subject.get("object-type") or "") == "aircraft":
        entity_type = ListEntityType.AIRCRAFT
    else:
        entity_type = ListEntityType.UNKNOWN
    identities = subject.findall("identity")
    identities.sort(key=lambda i: (i.get("main") or "") != "true")
    names: list[ListName] = []
    countries: list[str] = []
    births: list[str] = []
    places: list[str] = []
    for identity in identities:
        names += _names(identity)
        countries += [c.get("iso-code") or "" for c in identity.findall("nationality/country")]
        places += [a.get("place-id") or "" for a in identity.findall("address")]
        for dmy in identity.findall("day-month-year"):
            year, month, day = dmy.get("year"), dmy.get("month"), dmy.get("day")
            if year:
                births.append(
                    "-".join(p.zfill(2) if i else p for i, p in enumerate((year, month, day)) if p)
                )
    if not names:
        return None
    if not any(n.kind is ListNameKind.PRIMARY for n in names):
        names[0] = ListName(names[0].name)
    set_ids = [clean(s.text) or "" for s in elem.findall("sanctions-set-id")]
    progs = [programmes[s] for s in set_ids if s in programmes]
    listed = next(
        (
            m
            for m in reversed(elem.findall("modification"))
            if m.get("modification-type") == "listed"
        ),
        None,
    )
    entry = ListEntry(
        source_ref=ref[:100],
        entity_type=entity_type,
        names=tuple(names),
        programmes=unique(progs),
        countries=unique(countries),
        birth_dates=unique(births),
        listed_on=parse_date(listed.get("publication-date") or listed.get("enactment-date"))
        if listed is not None
        else None,
        remarks=remarks_text(subject.findtext("other-information")),
    )
    return _Target(entry, [p for p in places if p])


def _programmes(elem: Element) -> dict[str, str]:
    keys = elem.findall("program-key")
    key = next((k for k in keys if k.get("lang") == "eng"), keys[0] if keys else None)
    label = clean(key.text) if key is not None else None
    if label is None:
        return {}
    return {s.get("ssid") or "": label for s in elem.findall("sanctions-set") if s.get("ssid")}


class SwissSanctionsList:
    code = ScreeningListCode.CH_SECO

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        edition: str | None = None
        programmes: dict[str, str] = {}
        targets: list[_Target] = []
        place_countries: dict[str, str] = {}
        for event, elem, depth in stream(fetched.content):
            if event == "start" and depth == 0:
                if elem.tag != "swiss-sanctions-list":
                    raise ListFormatError(f"Swiss list: unexpected root {elem.tag!r}")
                edition = elem.get("date")
            if event != "end" or depth != 1:
                continue
            if elem.tag == "sanctions-program":
                programmes.update(_programmes(elem))
            elif elem.tag == "target" and (target := _target(elem, programmes)):
                targets.append(target)
            elif elem.tag == "place":
                country = elem.find("country")
                if country is not None and country.get("iso-code") and elem.get("ssid"):
                    place_countries[elem.get("ssid") or ""] = country.get("iso-code") or ""
            elem.clear()
        if edition is None:
            raise ListFormatError("Swiss list: no edition date")
        entries = [
            replace(
                t.entry,
                countries=unique(
                    [*t.entry.countries, *(place_countries.get(p, "") for p in t.place_ids)]
                ),
            )
            for t in targets
        ]
        return ListSnapshot(
            list_code=self.code,
            version_label=edition,
            published_at=parse_datetime(edition),
            source_url=fetched.url,
            entries=tuple(entries),
        )
