"""List adapters read recorded synthetic fixtures in each publisher's format (ADR 0234). No
network: `parse` is pure."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.clients.screening_lists.base import ListEntry, ListFormatError, ListSnapshot
from app.clients.screening_lists.ca_sema import aliases
from app.clients.screening_lists.us_csl import sub_list
from app.core.screening_constants import (
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)
from tests.clients.screening_lists.helpers import (
    AU_HEADER,
    AU_ROWS,
    REAL_LISTS,
    au_xlsx,
    fetched,
    fixture_bytes,
    source,
)

C = ScreeningListCode


def _parse(code: ScreeningListCode, content: bytes | None = None, **kw: object) -> ListSnapshot:
    return source(code).parse(fetched(fixture_bytes(code) if content is None else content, **kw))  # type: ignore[arg-type]


def _by_ref(snapshot: ListSnapshot) -> dict[str, ListEntry]:
    return {e.source_ref: e for e in snapshot.entries}


def _names(entry: ListEntry) -> list[tuple[str, ListNameKind, AliasStrength]]:
    return [(n.name, n.kind, n.strength) for n in entry.names]


# ---------------------------------------------------------------- every adapter


@pytest.mark.parametrize("code", REAL_LISTS)
def test_every_adapter_reads_its_fixture(code: ScreeningListCode) -> None:
    snapshot = _parse(code)
    assert snapshot.list_code is code
    assert snapshot.version_label
    assert snapshot.entries
    for entry in snapshot.entries:
        assert entry.source_ref
        assert entry.names
        assert sum(n.kind is ListNameKind.PRIMARY for n in entry.names) >= 1
        assert len(entry.fingerprint()) == 64


@pytest.mark.parametrize("code", REAL_LISTS)
def test_the_same_file_twice_has_the_same_content_hash(code: ScreeningListCode) -> None:
    assert _parse(code).content_hash() == _parse(code).content_hash()


@pytest.mark.parametrize("code", REAL_LISTS)
def test_every_adapter_finds_the_synthetic_target(code: ScreeningListCode) -> None:
    names = {n.name.casefold() for e in _parse(code).entries for n in e.names}
    assert any("zorvanthe" in n or "sergeyev" in n for n in names)


@pytest.mark.parametrize(
    ("code", "garbage"),
    [
        (C.US_CSL, b"<html>maintenance</html>"),
        (C.US_CSL, b'{"items": []}'),
        (C.UK_SL, b"<Other/>"),
        (C.UK_SL, b"not xml at all"),
        (C.UN_SC, b"<Designations/>"),
        (C.EU_FSF, b"<export/>"),
        (C.CA_SEMA, b"<records/>"),
        (C.AU_DFAT, b"PK\x03\x04 broken zip"),
        (C.CH_SECO, b"<swiss/>"),
    ],
)
def test_an_unexpected_format_is_a_format_error(code: ScreeningListCode, garbage: bytes) -> None:
    with pytest.raises(ListFormatError):
        _parse(code, garbage)


@pytest.mark.parametrize("code", [C.UK_SL, C.UN_SC, C.EU_FSF, C.CA_SEMA, C.CH_SECO])
def test_hostile_xml_entities_are_refused(code: ScreeningListCode) -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;">]><Designations>&lol2;</Designations>'
    )
    with pytest.raises(ListFormatError):
        _parse(code, bomb)


# ---------------------------------------------------------------- US CSL


def test_us_csl() -> None:
    snapshot = _parse(C.US_CSL)
    entries = _by_ref(snapshot)
    assert len(entries) == 5  # the entry without a name is skipped
    sdn = entries["90001"]
    assert sdn.entity_type is ListEntityType.ENTITY
    assert sdn.sub_list == "SDN"
    assert sdn.programmes == ("SYN-PROG", "SYN-EO")
    assert sdn.countries == ("XX",)
    assert sdn.listed_on == date(2022, 3, 1)
    # A repeat of the primary name among the aliases is dropped.
    assert _names(sdn) == [
        ("ZORVANTHE PETROTRADE LLC", ListNameKind.PRIMARY, AliasStrength.STRONG),
        ("ZORVAN PETRO TRADING", ListNameKind.ALIAS, AliasStrength.STRONG),
    ]
    el = entries["3e1f0c4b2a9d8e7f6a5b4c3d2e1f0a9b"]
    assert el.entity_type is ListEntityType.UNKNOWN  # BIS lists carry no type
    assert el.sub_list == "EL"
    person = entries["90002"]
    assert person.entity_type is ListEntityType.INDIVIDUAL
    assert person.birth_dates == ("1970-01-01", "circa 1971")
    assert entries["90003"].entity_type is ListEntityType.VESSEL
    assert entries["ab12"].countries == ("ZZ",)
    assert snapshot.version_label.startswith("2026-12-01T19:15:00+00:00")
    assert "2026-11-28" in snapshot.version_label
    assert snapshot.published_at == datetime(2026, 12, 1, 19, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    ("source_name", "expected"),
    [
        ("Specially Designated Nationals (SDN) - Treasury Department", "SDN"),
        ("Military End User (MEU) List - Bureau of Industry and Security", "MEU"),
        (
            "Non-SDN Menu-Based Sanctions List (NS-MBS List) - Treasury Department",
            "NS-MBS List",
        ),
        ("Some list without brackets", "Some list without brackets"),
    ],
)
def test_us_csl_sub_list(source_name: str, expected: str) -> None:
    assert sub_list(source_name) == expected


# ---------------------------------------------------------------- UK


def test_uk_sanctions_list() -> None:
    snapshot = _parse(C.UK_SL)
    assert snapshot.version_label == "2026-12-01"
    assert snapshot.published_at == datetime(2026, 12, 1, tzinfo=UTC)
    entries = _by_ref(snapshot)
    entity = entries["SYN0001"]
    assert entity.entity_type is ListEntityType.ENTITY
    assert entity.programmes == ("Synthetic Regime",)
    assert entity.sub_list == "UK"
    assert entity.countries == ("Examplestan",)
    assert entity.listed_on == date(2022, 3, 3)
    assert _names(entity) == [
        ("Zorvanthe Petrotrade LLC", ListNameKind.PRIMARY, AliasStrength.STRONG),
        ("Zorvanthe Petro-Trade", ListNameKind.ALIAS, AliasStrength.STRONG),
        ("Zorvan Petro Trading", ListNameKind.ALIAS, AliasStrength.STRONG),
        ("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK),  # "ALias", low quality
        ("Зорванте Петротрейд", ListNameKind.ORIGINAL_SCRIPT, AliasStrength.STRONG),
    ]
    person = entries["SYN0002"]
    assert person.entity_type is ListEntityType.INDIVIDUAL
    assert person.primary_name == "Ivanor Petrask SERGEYEV"  # Name1..Name5, then Name6
    assert person.birth_dates == ("dd/mm/1970", "01/01/1971")
    assert person.countries == ("Examplestan",)
    assert entries["SYN0003"].entity_type is ListEntityType.VESSEL


# ---------------------------------------------------------------- UN


def test_un_security_council_list() -> None:
    snapshot = _parse(C.UN_SC)
    assert snapshot.version_label == "2026-12-01T00:00:04.055Z"
    entries = _by_ref(snapshot)
    assert set(entries) == {"SYi.001", "SYe.001"}  # the de-listed individual is skipped
    person = entries["SYi.001"]
    assert person.primary_name == "IVANOR PETRASK SERGEYEV"
    assert _names(person)[1:] == [
        ("Ivanor Sergeev", ListNameKind.ALIAS, AliasStrength.STRONG),
        ("Ivo", ListNameKind.ALIAS, AliasStrength.WEAK),
        ("Иванор Петраск Сергеев", ListNameKind.ORIGINAL_SCRIPT, AliasStrength.STRONG),
    ]
    assert person.birth_dates == ("1970-01-01", "1969-1971")
    assert person.sub_list == "Synthetic"
    assert person.listed_on == date(2023, 10, 10)
    entity = entries["SYe.001"]
    assert entity.entity_type is ListEntityType.ENTITY
    assert entity.listed_on == date(2021, 2, 3)  # "2021-02-03-04:00"
    assert ("Orvanto Marine Kolvex", ListNameKind.FORMER, AliasStrength.STRONG) in _names(entity)


# ---------------------------------------------------------------- EU


def test_eu_financial_sanctions_files() -> None:
    snapshot = _parse(C.EU_FSF)
    assert snapshot.version_label == "2026-11-27T12:03:46.168+01:00 (file 900001)"
    entries = _by_ref(snapshot)
    company = entries["900101"]
    assert company.entity_type is ListEntityType.ENTITY
    assert company.sub_list == "EU.9001.01"
    assert company.programmes == ("SYN",)
    assert company.countries == ("XX",)
    assert company.listed_on == date(2022, 3, 1)
    assert company.remarks == "Synthetic entry for tests."
    assert _names(company)[0] == (
        "Zorvanthe Petrotrade LLC",
        ListNameKind.PRIMARY,
        AliasStrength.STRONG,
    )
    assert ("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK) in _names(company)
    person = entries["900201"]
    assert person.entity_type is ListEntityType.INDIVIDUAL
    assert person.listed_on is None
    assert person.countries == ("XX",)  # "00" (unknown) is left out
    assert person.birth_dates == ("1970-01-01",)
    # wholeName empty: first + last name.
    assert ("Ivanor Sergeev", ListNameKind.ALIAS, AliasStrength.STRONG) in _names(person)


def test_eu_token_is_not_part_of_the_stored_url() -> None:
    snapshot = _parse(C.EU_FSF)
    assert "token" not in snapshot.source_url


# ---------------------------------------------------------------- Canada


def test_canada_autonomous_sanctions_list() -> None:
    snapshot = _parse(C.CA_SEMA)
    assert snapshot.version_label == "2026-12-01T06:40:11+00:00"  # HTTP Last-Modified
    entries = _by_ref(snapshot)
    person = entries["Examplestan/1, Part 1/12"]
    assert person.entity_type is ListEntityType.INDIVIDUAL
    assert person.primary_name == "Ivanor Petrask Sergeyev"
    assert [n.name for n in person.names[1:]] == ["Ivanor Sergeev", "Ivo Sergeyev"]
    assert person.birth_dates == ("1970-01-01",)
    assert person.listed_on == date(2023, 10, 10)
    company = entries["Examplestan/1, Part 2/3"]
    assert [n.name for n in company.names] == [
        "Zorvanthe Petrotrade LLC",
        "Zorvan Petro Trading",
        "Kolvex, Ltd.",
        "ZPT",
    ]
    assert entries["Examplestan/1, Part 3/7"].entity_type is ListEntityType.VESSEL
    jv = entries["Justice for Victims of Corrupt Foreign Officials Regulations (JVCFOR)/3"]
    assert jv.programmes == (
        "Justice for Victims of Corrupt Foreign Officials Regulations (JVCFOR)",
    )
    # The same regime, schedule and item twice: the second gets a suffix.
    assert entries["Examplestan/1, Part 2/3#2"].primary_name == "Velantra Aero Works"


def test_canada_without_last_modified_uses_the_latest_listing() -> None:
    snapshot = _parse(C.CA_SEMA, last_modified=None)
    assert snapshot.version_label == "listed to 2026-11-30"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ("Kolvex; Orvanto", ["Kolvex", "Orvanto"]),
        ("Kolvex / Orvanto", ["Kolvex", "Orvanto"]),
        ("Kolvex, Orvanto", ["Kolvex", "Orvanto"]),
        ("Kolvex, Ltd.", ["Kolvex, Ltd."]),
        ("Kolvex,Orvanto", ["Kolvex,Orvanto"]),
    ],
)
def test_canada_alias_splitting(raw: str | None, expected: list[str]) -> None:
    assert aliases(raw) == expected


# ---------------------------------------------------------------- Australia


def test_australia_consolidated_list() -> None:
    snapshot = _parse(C.AU_DFAT)
    assert snapshot.version_label == "2026-11-26T23:56:16+00:00"
    entries = _by_ref(snapshot)
    assert set(entries) == {"8001", "8002", "8003"}  # alias rows join their primary row
    company = entries["8001"]
    assert company.entity_type is ListEntityType.ENTITY
    assert _names(company) == [
        ("Zorvanthe Petrotrade LLC", ListNameKind.PRIMARY, AliasStrength.STRONG),
        ("Zorvan Petro Trading", ListNameKind.ALIAS, AliasStrength.STRONG),
        ("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK),
        ("Зорванте Петротрейд", ListNameKind.ORIGINAL_SCRIPT, AliasStrength.STRONG),
    ]
    assert company.programmes == ("Autonomous (Synthetic)",)
    assert company.remarks == "Synthetic entry for tests."
    person = entries["8002"]
    assert person.entity_type is ListEntityType.INDIVIDUAL
    assert person.birth_dates == ("1970-01-01", "1971")
    assert person.countries == ("Examplestan",)
    assert entries["8003"].entity_type is ListEntityType.VESSEL


def test_australia_missing_columns_is_a_format_error() -> None:
    with pytest.raises(ListFormatError, match="missing columns"):
        _parse(C.AU_DFAT, au_xlsx(AU_ROWS, header=("Ref", "Name")))


def test_australia_alias_rows_beyond_z() -> None:
    rows = [AU_ROWS[0], ("8001aa", "Kolvex Line", "Entity", "Alias", "Strong")]
    entry = _by_ref(_parse(C.AU_DFAT, au_xlsx(rows)))["8001"]
    assert [n.name for n in entry.names] == ["Zorvanthe Petrotrade LLC", "Kolvex Line"]
    assert len(AU_HEADER) == 19


# ---------------------------------------------------------------- Switzerland


def test_swiss_sanctions_list() -> None:
    snapshot = _parse(C.CH_SECO)
    assert snapshot.version_label == "2026-11-20"
    entries = _by_ref(snapshot)
    assert set(entries) == {"1001", "1002", "1004"}  # 1003 is de-listed
    company = entries["1001"]
    assert company.programmes == ("SYN-CH",)
    assert company.countries == ("XX",)  # from the address's place
    assert company.listed_on == date(2022, 3, 2)
    assert company.remarks == "Synthetic entry for tests."
    assert _names(company) == [
        ("Zorvanthe Petrotrade LLC", ListNameKind.PRIMARY, AliasStrength.STRONG),
        ("Зорванте Петротрейд", ListNameKind.ORIGINAL_SCRIPT, AliasStrength.STRONG),
        ("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK),
    ]
    person = entries["1002"]
    assert person.primary_name == "Ivanor Sergeyev"  # name parts in their order
    assert ("Ivanor Sergeev", ListNameKind.FORMER, AliasStrength.STRONG) in _names(person)
    assert person.birth_dates == ("1970-01-01", "1971")
    assert person.countries == ("XX",)
    assert entries["1004"].entity_type is ListEntityType.VESSEL
    assert entries["1004"].listed_on is None
