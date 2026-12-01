"""US Consolidated Screening List (International Trade Administration), JSON.

Verified 2026-12-01 on https://www.trade.gov/consolidated-screening-list and the file itself:

- `GET https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json`, no key
  (the search API needs a `subscription-key` header; the bulk file doesn't). HEAD answers 404, so
  only GET is used. The CSV joins sub-fields with commas and can't be split reliably: JSON only.
- Top level: `results`, `total`, `offset`, `search_performed_at`, `sources_used[]` (`source`,
  `source_last_updated`, `last_imported`, `import_rate`).
- Entry: always `id`, `source`, `name`, `source_list_url`, `source_information_url`; optional
  `entity_number`, `type` (Entity/Individual/Vessel/Aircraft; Treasury lists only), `programs[]`,
  `alt_names[]`, `addresses[{address, city, state, postal_code, country}]`, `nationalities[]`,
  `citizenships[]`, `dates_of_birth[]`, `start_date`, `remarks`, `country` (ACN only). Keys are
  absent, not null, when a source doesn't use them.
- `source` names 12-13 lists, e.g. "Specially Designated Nationals (SDN) - Treasury Department",
  "Entity List (EL) - Bureau of Industry and Security"; the abbreviation in brackets is the sub-list.
- No version field: the edition is `search_performed_at` plus each source's `source_last_updated`.
- Licence: US public domain (ITA's data catalogue, https://www.trade.gov/data.json). ITA asks users
  to check the Federal Register before acting on a match (shown with every result).
"""

from __future__ import annotations

import json
import re
from typing import Any, Final

from app.clients.screening_lists.base import (
    FetchedList,
    ListEntry,
    ListFormatError,
    ListName,
    ListSnapshot,
)
from app.clients.screening_lists.http import download
from app.clients.screening_lists.parsing import (
    name_text,
    parse_date,
    parse_datetime,
    remarks_text,
    unique,
)
from app.core.screening_constants import (
    LISTS,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)

URL: Final = LISTS[ScreeningListCode.US_CSL].source_url
_ABBREVIATION = re.compile(r"\(([A-Z][A-Za-z0-9 -]{0,20})\)")
_TYPES: Final = {
    "entity": ListEntityType.ENTITY,
    "individual": ListEntityType.INDIVIDUAL,
    "vessel": ListEntityType.VESSEL,
    "aircraft": ListEntityType.AIRCRAFT,
}


def sub_list(source: str) -> str:
    """`Entity List (EL) - Bureau of Industry and Security` -> `EL`."""
    m = _ABBREVIATION.search(source)
    return m[1] if m else source[:100]


def _strings(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(v) for v in raw if isinstance(v, str | int)]
    if isinstance(raw, str):
        return [raw]
    return []


def _entry(raw: dict[str, Any]) -> ListEntry | None:
    name = name_text(raw.get("name"))
    ref = raw.get("id")
    if not name or not ref:
        return None
    names = [ListName(name)]
    names += [
        ListName(alias, ListNameKind.ALIAS)
        for a in _strings(raw.get("alt_names"))
        if (alias := name_text(a)) and alias != name
    ]
    countries = [str(a.get("country")) for a in raw.get("addresses") or [] if isinstance(a, dict)]
    countries += _strings(raw.get("nationalities")) + _strings(raw.get("citizenships"))
    countries += _strings(raw.get("country"))
    source = str(raw.get("source") or "")
    return ListEntry(
        source_ref=str(ref)[:100],
        entity_type=_TYPES.get(str(raw.get("type") or "").lower(), ListEntityType.UNKNOWN),
        names=tuple(names),
        sub_list=sub_list(source) if source else None,
        programmes=unique(_strings(raw.get("programs"))),
        countries=unique([c for c in countries if c and c != "None"]),
        birth_dates=unique(_strings(raw.get("dates_of_birth"))),
        listed_on=parse_date(raw.get("start_date")),
        remarks=remarks_text(raw.get("remarks") if isinstance(raw.get("remarks"), str) else None),
    )


class UsConsolidatedScreeningList:
    code = ScreeningListCode.US_CSL

    def __init__(self, *, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._timeout_s, self._max_bytes = url, timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(self._url, timeout_s=self._timeout_s, max_bytes=self._max_bytes)

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        try:
            doc = json.loads(fetched.content)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ListFormatError("US CSL: not JSON") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("results"), list):
            raise ListFormatError("US CSL: no `results` array")
        entries = [e for r in doc["results"] if isinstance(r, dict) and (e := _entry(r))]
        performed = parse_datetime(doc.get("search_performed_at"))
        sources = [s for s in doc.get("sources_used") or [] if isinstance(s, dict)]
        latest = max((str(s.get("source_last_updated") or "") for s in sources), default="")
        label = performed.isoformat() if performed else fetched.fetched_at.isoformat()
        if latest:
            label = f"{label} (sources updated to {latest})"
        return ListSnapshot(
            list_code=self.code,
            version_label=label[:200],
            published_at=performed or fetched.last_modified,
            source_url=fetched.url,
            entries=tuple(entries),
        )
