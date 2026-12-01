"""EU Financial Sanctions Files (European Commission, DG FISMA), XML version 1.1.

Verified 2026-12-01 on data.europa.eu (dataset "Consolidated list of persons, groups and entities
subject to EU financial sanctions") and the FSF public RSS feed, and on the file itself:

- `GET https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content?token=…`;
  without a token 403. The dataset page publishes a token that works without logging in; registered
  EU Login users get their own (FSF manual). It is a setting (`SCREENING_EU_FSF_TOKEN`), never
  logged or stored with the version.
- Root `<export xmlns="http://eu.europa.ec/fpi/fsd/export" generationDate="…" globalFileId="…">`
  holding `sanctionEntity` (`logicalId`, `euReferenceNumber`, `unitedNationId`, `designationDate`)
  with `regulation@programme`, `subjectType@code` (person/enterprise), `nameAlias` (`wholeName`
  always set, `firstName`/`middleName`/`lastName`, `nameLanguage`, `strong`), `citizenship`
  and `address` (`countryIso2Code`), `birthdate` (`birthdate` or `year`), `remark`.
- The list has no primary-name flag: the first `nameAlias` is shown as the primary name.
- Licence: European Commission reuse notice (Decision 2011/833/EU; CC BY 4.0 per the Commission's
  legal notice). Files change only when the list does; RSS items carry a SHA-1 checksum.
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

URL: Final = LISTS[ScreeningListCode.EU_FSF].source_url
NS: Final = "{http://eu.europa.ec/fpi/fsd/export}"
_TYPES: Final = {"person": ListEntityType.INDIVIDUAL, "enterprise": ListEntityType.ENTITY}


def _alias_name(alias: Element) -> str | None:
    whole = name_text(alias.get("wholeName"))
    if whole:
        return whole
    parts = [alias.get(a) for a in ("firstName", "middleName", "lastName")]
    return name_text(" ".join(p for p in parts if p))


def _entry(elem: Element) -> ListEntry | None:
    ref = clean(elem.get("logicalId"))
    names: list[ListName] = []
    for i, alias in enumerate(elem.findall(f"{NS}nameAlias")):
        text = _alias_name(alias)
        if not text:
            continue
        strong = (alias.get("strong") or "true").casefold() != "false"
        kind = ListNameKind.PRIMARY if i == 0 else ListNameKind.ALIAS
        names.append(ListName(text, kind, AliasStrength.STRONG if strong else AliasStrength.WEAK))
    if not ref or not names:
        return None
    if names[0].kind is not ListNameKind.PRIMARY:
        names[0] = ListName(names[0].name)
    subject = elem.find(f"{NS}subjectType")
    code = (subject.get("code") or "").casefold() if subject is not None else ""
    regulation = elem.find(f"{NS}regulation")
    programme = clean(regulation.get("programme")) if regulation is not None else None
    countries = [
        c.get("countryIso2Code") or ""
        for c in [*elem.findall(f"{NS}citizenship"), *elem.findall(f"{NS}address")]
    ]
    births = [b.get("birthdate") or b.get("year") or "" for b in elem.findall(f"{NS}birthdate")]
    remark = elem.find(f"{NS}remark")
    return ListEntry(
        source_ref=ref[:100],
        entity_type=_TYPES.get(code, ListEntityType.UNKNOWN),
        names=tuple(names),
        sub_list=clean(elem.get("euReferenceNumber")),
        programmes=unique([programme] if programme else []),
        countries=unique([c for c in countries if c and c != "00"]),
        birth_dates=unique(births),
        listed_on=parse_date(elem.get("designationDate")),
        remarks=remarks_text(remark.text if remark is not None else None),
    )


class EuFinancialSanctionsFiles:
    code = ScreeningListCode.EU_FSF

    def __init__(self, *, token: str, timeout_s: float, max_bytes: int, url: str = URL) -> None:
        self._url, self._token = url, token
        self._timeout_s, self._max_bytes = timeout_s, max_bytes

    async def fetch(self) -> FetchedList:
        return await download(
            self._url,
            params={"token": self._token},
            display_url=self._url,
            timeout_s=self._timeout_s,
            max_bytes=self._max_bytes,
        )

    def parse(self, fetched: FetchedList) -> ListSnapshot:
        generated: str | None = None
        file_id: str | None = None
        entries: list[ListEntry] = []
        for event, elem, depth in stream(fetched.content):
            if event == "start" and depth == 0:
                if elem.tag != f"{NS}export":
                    raise ListFormatError(f"EU list: unexpected root {elem.tag!r}")
                generated, file_id = elem.get("generationDate"), elem.get("globalFileId")
            if event == "end" and depth == 1:
                if elem.tag == f"{NS}sanctionEntity" and (entry := _entry(elem)):
                    entries.append(entry)
                elem.clear()
        if generated is None:
            raise ListFormatError("EU list: no generationDate")
        label = f"{generated} (file {file_id})" if file_id else generated
        return ListSnapshot(
            list_code=self.code,
            version_label=label[:200],
            published_at=parse_datetime(generated),
            source_url=fetched.url,
            entries=tuple(entries),
        )
