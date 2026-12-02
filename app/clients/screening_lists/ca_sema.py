"""Consolidated Canadian Autonomous Sanctions List (Global Affairs Canada), XML.

Verified 2026-12-02 on https://www.international.gc.ca (the list page) and open.canada.ca record
ab076f2e-94b1-4039-bb3d-58002deb826d, and on the file itself:

- `GET https://www.international.gc.ca/world-monde/assets/office_docs/international_relations-
  relations_internationales/sanctions/sema-lmes.xml`, no login. No CSV.
- Root `<data-set>` with flat `<record>` elements and bilingual tag names: `Country-Pays` (the
  regime, "English / French"), `LastName-NomDeFamille`, `GivenName-Prenom`, `Aliases-Alias` (free
  text, separated by `;`, `,` or `/`), `DateOfBirthOrShipBuildDate-…`, `EntityOrShip-EntiteOuNavire`,
  `TitleOrShipType-TitreOuTypeDeNavire`, `ShipIMONumber-NumeroOMIDuNavire`, `Schedule-Annexe`,
  `Item-NumeroDarticle`, `DateOfListing-DateDinscription`. Fields carry stray spaces.
- No record id and no version inside the file: the id is regime + schedule + item (TODO(verify):
  that this is unique; a repeat gets a `#n` suffix), the edition is the HTTP `Last-Modified`, else
  the latest listing date.
- Licence: Open Government Licence - Canada 2.0 (the open.canada.ca record); attribution "Contains
  information licensed under the Open Government Licence - Canada."
"""

from __future__ import annotations

import re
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
    child_text,
    name_text,
    parse_date,
    stream,
    unique,
)
from app.core.screening_constants import (
    LISTS,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)

URL: Final = LISTS[ScreeningListCode.CA_SEMA].source_url
# Aliases: `;` and `/` always separate; a comma separates only when followed by a space and the
# next part isn't a legal form ("Kolvex, Ltd." stays one name).
_ALIAS_SPLIT = re.compile(r"\s*[;/]\s*|,\s+(?!(?:ltd|llc|inc|limited|co)\b)", re.IGNORECASE)


def aliases(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [t for part in _ALIAS_SPLIT.split(raw) if (t := name_text(part))]


def _record(elem: Element) -> tuple[str, ListEntry] | None:
    entity = name_text(child_text(elem, "EntityOrShip-EntiteOuNavire"))
    given = child_text(elem, "GivenName-Prenom")
    last = child_text(elem, "LastName-NomDeFamille")
    person = name_text(" ".join(p for p in (given, last) if p))
    primary = entity or person
    if not primary:
        return None
    regime = child_text(elem, "Country-Pays") or ""
    regime_en = regime.split(" / ")[0].strip()
    schedule = child_text(elem, "Schedule-Annexe") or ""
    item = child_text(elem, "Item-NumeroDarticle") or ""
    ship = bool(child_text(elem, "ShipIMONumber-NumeroOMIDuNavire")) or (
        entity is not None
        and "|" in (child_text(elem, "TitleOrShipType-TitreOuTypeDeNavire") or "")
    )
    if entity is None:
        entity_type = ListEntityType.INDIVIDUAL
    else:
        entity_type = ListEntityType.VESSEL if ship else ListEntityType.ENTITY
    names = [ListName(primary)]
    names += [
        ListName(a, ListNameKind.ALIAS)
        for a in aliases(child_text(elem, "Aliases-Alias"))
        if a != primary
    ]
    born = child_text(
        elem, "DateOfBirthOrShipBuildDate-DateDeNaissanceOuDateDeConstructionDuNavire"
    )
    key = "/".join(p for p in (regime_en, schedule, item) if p) or primary
    entry = ListEntry(
        source_ref=key[:100],
        entity_type=entity_type,
        names=tuple(names),
        sub_list=regime_en[:200] or None,
        programmes=unique([regime_en] if regime_en else []),
        birth_dates=unique([born] if born and entity_type is ListEntityType.INDIVIDUAL else []),
        listed_on=parse_date(child_text(elem, "DateOfListing-DateDinscription")),
    )
    return key, entry


class CanadaAutonomousSanctionsList:
    code = ScreeningListCode.CA_SEMA

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        entries: list[ListEntry] = []
        seen: dict[str, int] = {}
        root_seen = False
        for event, elem, depth in stream(fetched.content):
            if event == "start" and depth == 0:
                if elem.tag != "data-set":
                    raise ListFormatError(f"Canada list: unexpected root {elem.tag!r}")
                root_seen = True
            if event == "end" and depth == 1:
                if elem.tag == "record" and (found := _record(elem)):
                    key, entry = found
                    seen[key] = seen.get(key, 0) + 1
                    if seen[key] > 1:
                        entry = replace(entry, source_ref=f"{key}#{seen[key]}"[:100])
                    entries.append(entry)
                elem.clear()
        if not root_seen:
            raise ListFormatError("Canada list: empty document")
        latest = max((e.listed_on for e in entries if e.listed_on), default=None)
        if fetched.last_modified is not None:
            label = fetched.last_modified.isoformat()
        elif latest is not None:
            label = f"listed to {latest.isoformat()}"
        else:
            label = fetched.fetched_at.isoformat()
        return ListSnapshot(
            list_code=self.code,
            version_label=label,
            published_at=fetched.last_modified,
            source_url=fetched.url,
            entries=tuple(entries),
        )
