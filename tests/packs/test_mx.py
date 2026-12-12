"""Mexico pack identity (#143): padrones, e.firma, calendar, retention and record language.

Expected values are read from the statutes (CFF arts. 11, 12, 17-D, 30; Ley Aduanera art. 59;
Código de Comercio arts. 37-38; LISR art. 9; RGCE 2026 Anexo 10), not from the pack's code.
Synthetic RFCs only (computed with the SAT Annex 3 mod 11 rule).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.base import OTHER_REGISTRATION, TRADE_RECORD_TYPES
from app.packs.facts import RECORDS, FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.mx import facts as mx_facts
from app.packs.mx.pack import rfc_check_char
from app.packs.registry import get_pack, record_retention
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService, tier_of
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_baseline import full_content
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

MX = get_pack("MX")
READ_ON = "read 2026-12-04"
OFFICIAL = "https://www.diputados.gob.mx/LeyesBiblio/pdf/"
ARCHIVE = "https://web.archive.org/web/"


def synth_rfc(body: str) -> str:
    """A synthetic company RFC: 3 letters + YYMMDD + 2-character homoclave + its check char."""
    return body + rfc_check_char(body)


COMPANY_RFC = synth_rfc("EXF2001019Z")
OTHER_RFC = synth_rfc("EXG2003157A")  # a second Mexican legal entity of the same workspace


# --- AC1: the four registrations


def test_ac1_registrations() -> None:
    codes = [r.code for r in MX.registration_types()]
    assert codes == [
        "PADRON_IMPORTADORES",
        "PADRON_SECTORIAL",
        "PADRON_EXPORTADORES_SECTORIAL",
        "EFIRMA",
        "RFC",
        "OTHER",
    ]
    assert MX.registration_types()[-1] is OTHER_REGISTRATION

    padron = MX.registration_type("padron_importadores")
    sector = MX.registration_type("PADRON_SECTORIAL")
    export = MX.registration_type("PADRON_EXPORTADORES_SECTORIAL")
    efirma = MX.registration_type("EFIRMA")
    assert padron is not None
    assert sector is not None
    assert export is not None
    assert efirma is not None
    assert padron.name == "Padrón de importadores"
    assert sector.name == "Padrón de importadores de sectores específicos"
    assert export.name == "Padrón de exportadores sectorial"
    assert efirma.name == "e.firma (FIEL)"
    for reg in (padron, sector, export, efirma):
        assert reg.hint
        assert reg.hint == reg.hint.strip()
        assert "agent" not in reg.hint.lower()
        assert not reg.on_trade_documents
    # Sector padrones: one registration per sector. e.firma lapses; the padrones don't.
    assert (sector.multiple, export.multiple, padron.multiple, efirma.multiple) == (
        True,
        True,
        False,
        False,
    )
    assert (efirma.expires, padron.expires, sector.expires, export.expires) == (
        True,
        False,
        False,
        False,
    )
    assert "RFC" in padron.hint
    # No registration has a status: a suspension ends or archives the registration.
    for reg in (padron, sector, export):
        assert "archive" in reg.hint
        assert "RFC" in reg.hint
        assert "active or suspended" not in reg.hint
    assert "four years" in efirma.hint  # CFF art. 17-D
    assert "1-16" in sector.hint
    assert "1-15" in export.hint


def test_ac1_padron_importadores_is_the_rfc() -> None:
    result = MX.validate_registration("PADRON_IMPORTADORES", COMPANY_RFC.lower())
    assert result.ok, result.message
    assert result.value == COMPANY_RFC
    assert not result.warnings
    # A wrong check character warns (the RFC check is unofficial), a misshapen RFC is refused.
    other = "A" if COMPANY_RFC[-1] != "A" else "B"
    assert MX.validate_registration("PADRON_IMPORTADORES", COMPANY_RFC[:-1] + other).warnings
    bad = MX.validate_registration("PADRON_IMPORTADORES", "123")
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    empty = MX.validate_registration("PADRON_IMPORTADORES", "  ")
    assert (empty.ok, empty.code) == (False, ValidationCode.REQUIRED)


@pytest.mark.parametrize(
    ("sector", "expected"),
    [
        ("1", "1"),
        ("Sector 1", "1"),
        ("sector 01", "1"),
        (" 16 ", "16"),
        ("SECTOR-10", "10"),
        ("-2", "2"),
    ],
)
def test_ac1_import_sector_is_the_rfc_and_sector(sector: str, expected: str) -> None:
    result = MX.validate_registration("PADRON_SECTORIAL", f"{COMPANY_RFC.lower()} {sector}")
    assert result.ok, result.message
    assert result.value == f"{COMPANY_RFC} sector {expected}"
    assert not result.warnings


@pytest.mark.parametrize(
    "raw",
    [
        f"{COMPANY_RFC} 0",
        f"{COMPANY_RFC} 17",
        f"{COMPANY_RFC} Sector 17",
        f"{COMPANY_RFC} Químicos",
        f"{COMPANY_RFC} 1A",
        f"{COMPANY_RFC} 100",
        COMPANY_RFC,  # the sector is missing
        "1",  # the RFC is missing
        "Sector 1",
        "EXF2013019ZA 1",  # month 13: not an RFC
    ],
)
def test_ac1_import_sector_outside_anexo_10_is_refused(raw: str) -> None:
    result = MX.validate_registration("PADRON_SECTORIAL", raw)
    assert (result.ok, result.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert "1 to 16" in (result.message or "")
    assert "RFC" in (result.message or "")


def test_ac1_sector_padron_rfc_check_character_warns() -> None:
    other = "A" if COMPANY_RFC[-1] != "A" else "B"
    result = MX.validate_registration("PADRON_SECTORIAL", f"{COMPANY_RFC[:-1]}{other} 1")
    assert result.ok, result.message
    assert result.value == f"{COMPANY_RFC[:-1]}{other} sector 1"
    assert result.warnings


@pytest.mark.parametrize(("sector", "expected"), [("3", "3"), ("Sector 15", "15"), ("08", "8")])
def test_ac1_export_sector_is_the_rfc_and_sector(sector: str, expected: str) -> None:
    result = MX.validate_registration("PADRON_EXPORTADORES_SECTORIAL", f"{COMPANY_RFC} {sector}")
    assert result.value == f"{COMPANY_RFC} sector {expected}"


@pytest.mark.parametrize("sector", ["0", "16", "Sector 16"])
def test_ac1_export_sector_outside_anexo_10_is_refused(sector: str) -> None:
    result = MX.validate_registration("PADRON_EXPORTADORES_SECTORIAL", f"{COMPANY_RFC} {sector}")
    assert (result.ok, result.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert "1 to 15" in (result.message or "")


@pytest.mark.parametrize("code", ["PADRON_SECTORIAL", "PADRON_EXPORTADORES_SECTORIAL"])
def test_ac1_two_entities_in_the_same_sector_get_distinct_numbers(code: str) -> None:
    """Registration numbers are unique per workspace across legal entities (type, number), so two
    Mexican entities in sector 1 must not share a number; one entity's sectors don't either."""
    first = MX.validate_registration(code, f"{COMPANY_RFC} sector 1").value
    second = MX.validate_registration(code, f"{OTHER_RFC} sector 1").value
    other_sector = MX.validate_registration(code, f"{COMPANY_RFC} sector 3").value
    assert None not in (first, second, other_sector)
    assert len({first, second, other_sector}) == 3


def test_ac1_sector_padron_required() -> None:
    for code in ("PADRON_SECTORIAL", "PADRON_EXPORTADORES_SECTORIAL"):
        result = MX.validate_registration(code, " ")
        assert (result.ok, result.code) == (False, ValidationCode.REQUIRED)


def test_ac1_sector_lists_match_anexo_10() -> None:
    from app.packs.mx.registrations import EXPORT_SECTORS, IMPORT_SECTORS

    # RGCE 2026 Anexo 10: part I has 16 sectors, part II 15, numbered from 1.
    assert list(IMPORT_SECTORS) == [str(n) for n in range(1, 17)]
    assert list(EXPORT_SECTORS) == [str(n) for n in range(1, 16)]
    assert IMPORT_SECTORS["1"] == "Productos químicos"
    assert IMPORT_SECTORS["16"] == "Automotriz"
    assert EXPORT_SECTORS["3"] == "Tequila"
    assert EXPORT_SECTORS["15"] == "Aluminio"


def test_ac1_efirma_is_the_certificate_serial() -> None:
    serial = "00001000000700000001"  # synthetic
    assert MX.validate_registration("EFIRMA", f" {serial} ").value == serial
    assert not MX.validate_registration("EFIRMA", "").ok
    assert not MX.validate_registration("EFIRMA", "9" * 65).ok


def test_ac1_example_chemicals_importer() -> None:
    """Ticket §7: a chemicals importer holds the padrón, sector 1 and an e.firma."""
    held = {
        "PADRON_IMPORTADORES": COMPANY_RFC,
        "PADRON_SECTORIAL": f"{COMPANY_RFC} Sector 1",
        "EFIRMA": "00001000000700000002",
    }
    values = {code: MX.validate_registration(code, raw).value for code, raw in held.items()}
    assert values == {
        "PADRON_IMPORTADORES": COMPANY_RFC,
        "PADRON_SECTORIAL": f"{COMPANY_RFC} sector 1",
        "EFIRMA": "00001000000700000002",
    }


# --- AC2: calendar and retention


def _kept_until(start: StartEvent, years: int, record_day: date) -> date:
    """The last day the law keeps a record (the test's reading of the statutes).

    FILING_DEADLINE: CFF art. 30 counts from the related return, at the latest the annual return,
    due within three months of the fiscal (calendar, art. 11) year end: 31 March (LISR art. 9).
    ISSUE: the record's own date (Código de Comercio art. 38)."""
    if start is StartEvent.FILING_DEADLINE:
        return date(record_day.year + 1 + years, 3, 31)
    assert start is StartEvent.ISSUE
    try:
        return record_day.replace(year=record_day.year + years)
    except ValueError:  # 29 February: the day before the anniversary
        return date(record_day.year + years, 2, 28)


def _every_day(first: date, last: date) -> Iterator[date]:
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def _row_document_types() -> frozenset[str]:
    return frozenset(doc for row in MX.retention for doc in row.document_types)


def test_ac2_calendar_and_retention() -> None:
    (cal,) = MX.calendar
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country, cal.holiday_subdivision) == (
        HolidaySource.PYTHON_HOLIDAYS,
        "MX",
        None,
    )
    assert MX.calendar_on(date(2026, 12, 4)) is cal
    assert any("5 May" in n for n in cal.notes)  # CFF art. 12, not in python-holidays
    assert cal.status is FactStatus.TO_VERIFY

    rows = {r.code: r for r in MX.retention}
    assert set(rows) == {"TAX_RECORDS", "CUSTOMS_RECORDS", "COMMERCIAL_RECORDS"}
    tax, customs, commercial = (
        rows["TAX_RECORDS"],
        rows["CUSTOMS_RECORDS"],
        rows["COMMERCIAL_RECORDS"],
    )
    assert (tax.years, tax.start) == (5, StartEvent.FILING_DEADLINE)
    assert tax.legal_basis.startswith("CFF art. 30")
    assert set(tax.document_types) == TRADE_RECORD_TYPES
    assert (customs.years, customs.start) == (5, StartEvent.FILING_DEADLINE)
    assert customs.legal_basis.startswith("Ley Aduanera art. 59 fr. V")
    assert "CUSTOMS_DEC" in customs.document_types
    assert set(customs.document_types) <= KNOWN_DOCUMENT_TYPES
    assert (commercial.years, commercial.start) == (10, StartEvent.ISSUE)
    assert commercial.legal_basis.startswith("Código de Comercio art. 38")
    for row in MX.retention:
        assert row.status is FactStatus.TO_VERIFY
        assert row.provenance.verify
        assert row.direction is None
        assert row.legal_basis

    rule = record_retention("MX")
    assert rule is MX.record_retention
    assert record_retention("mx") is rule
    assert rule.years == 10
    # Every document type a retention row keeps, the pedimento file's LC and INS included.
    assert rule.document_types == TRADE_RECORD_TYPES | {"LC", "INS"}
    assert rule.document_types == _row_document_types()
    assert rule.sources
    assert all(s.startswith(OFFICIAL) for s in rule.sources)
    assert rule.retain_until("CI", date(2026, 3, 15)) == date(2036, 3, 15)
    assert rule.retain_until("LC", date(2026, 3, 15)) == date(2036, 3, 15)
    assert rule.retain_until("INS", date(2026, 3, 15)) == date(2036, 3, 15)
    assert rule.retain_until("PO", date(2026, 3, 15)) is None
    # The default (_global) rule is no longer what Mexico gets.
    assert rule is not record_retention("ZZ")


def test_ac2_deletion_never_releases_a_record_before_the_law_does() -> None:
    """For every issue date (leap days and year ends included), a deleted workspace keeps every
    document a retention row covers at least until every MX row that covers it ends."""
    rule = record_retention("MX")
    docs = sorted(_row_document_types())
    assert {"LC", "INS"} <= set(docs)  # the pedimento file's types, beyond the trade records
    for issued in _every_day(date(2026, 1, 1), date(2028, 12, 31)):
        for doc in docs:
            kept = rule.retain_until(doc, issued)
            assert kept is not None, (doc, issued)
            for row in MX.retention:
                if doc in row.document_types:
                    assert kept >= _kept_until(row.start, row.years, issued), (row.code, issued)


def test_ac2_tax_records_example_from_the_notes() -> None:
    tax = next(r for r in MX.retention if r.code == "TAX_RECORDS")
    assert _kept_until(tax.start, tax.years, date(2026, 6, 30)) == date(2032, 3, 31)
    assert "31 March 2032" in tax.notes[0]


def test_ac2_fiscal_year_and_language() -> None:
    assert MX.fiscal_year_start_month == 1  # CFF art. 11: the calendar year
    (lang,) = MX.document_languages
    assert (lang.document, lang.languages) == (RECORDS, ("es",))
    assert "art. 37" in lang.rule
    assert lang.status is FactStatus.TO_VERIFY


# --- AC3: every fact is sourced (URL + access date) or absent with a register entry


def test_ac3_no_unsourced_facts() -> None:
    keyed = dict(MX.keyed_facts())
    # The identity facts are present; later MX tickets (#148 customs value, #151 tax) add keys of
    # their own, and the provenance checks below run over every key.
    assert set(keyed) >= {
        "retention:TAX_RECORDS",
        "retention:CUSTOMS_RECORDS",
        "retention:COMMERCIAL_RECORDS",
        "calendar",
        "document_language:RECORDS",
    }
    for key, fact in keyed.items():
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY, key
        assert p.verify, key
        assert p.verify.strip(), key
        assert "Mexico" in p.verify, key
        assert READ_ON in p.sources, key
        urls = [s for s in p.sources if s != READ_ON]
        assert urls, key
        assert all(s.startswith("https://") for s in urls), key
        # The statutes: the official URL and the archived copy that was read.
        if key != "calendar" or any(s.startswith(OFFICIAL) for s in urls):
            official = [s for s in urls if s.startswith(OFFICIAL)]
            assert official, key
            for url in official:
                assert any(s.startswith(ARCHIVE) and s.endswith(url) for s in urls), (key, url)

    # Every MX datum to verify, and each TODO(verify) note #143 left, has its register entry.
    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    mx_data = {d.key for d in vr.unverified_data() if d.country == "MX"}
    assert {f"pack:MX:{key}" for key in keyed} <= mx_data
    assert {f"pack:MX:{key}" for key in keyed} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "MX-PADRON-REGISTRATIONS",
        "MX-FISCAL-YEAR",
        "MX-RECORD-RETENTION",
        "MX-TAX-RECORDS-RETENTION",
        "MX-CUSTOMS-RECORDS-RETENTION",
        "MX-WORKING-WEEK",
        "MX-RECORDS-LANGUAGE",
        # Existing entries stay (ticket #143 §2).
        "MX-IMMEX-LIVE-TEXTS",
        "MX-IMMEX-12-MONTHS",
        "MX-RGCE-4-3-1",
    } <= ids
    files = ["app/packs/mx/registrations.py", "app/packs/mx/pack.py"]
    notes = vr.occurrences(files)
    assert {o.path for o in notes} == set(files)
    texts = [(a.path, a.text) for item in register.items for a in item.anchors if a.text]
    for note in notes:
        assert any(path == note.path and text in note.text for path, text in texts), note


def test_ac3_record_retention_cites_its_statutes() -> None:
    rule = MX.record_retention
    assert rule is not None
    assert set(rule.sources) == {mx_facts.CCOM, mx_facts.CFF, mx_facts.LADUA}
    assert "art. 38" in rule.basis
    assert "art. 30" in rule.basis
    assert "art. 59" in rule.basis
    assert "letter of credit" in rule.basis
    assert "insurance" in rule.basis


# --- AC4: contents clean, tiers


def test_ac4_mx_contents_clean() -> None:
    assert problems(MX) == []
    assert full_content(MX)
    rows = {r.row.value: r.depth.value for r in tier_of(MX).rows}
    assert rows["registrations"] == "deep"
    assert rows["retention"] == "deep"


# --- The country pack endpoint serves the new facts

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


class _Enabled:
    async def codes(self) -> list[str]:
        return ["MX"]


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="MX", timezone="America/Mexico_City")


@pytest.fixture
def mx_service(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    viewer = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: viewer
    with clock.frozen_at(NOW):
        yield


@pytest.mark.usefixtures("mx_service")
async def test_endpoint_serves_mx_registrations_and_facts(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/country-packs/MX")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fiscal_year_start_month"] == 1
    assert [x["code"] for x in body["registrations"]] == [
        "PADRON_IMPORTADORES",
        "PADRON_SECTORIAL",
        "PADRON_EXPORTADORES_SECTORIAL",
        "EFIRMA",
        "RFC",
        "OTHER",
    ]
    assert body["calendar"][0]["holiday_country"] == "MX"
    assert {x["code"] for x in body["retention"]} == {
        "TAX_RECORDS",
        "CUSTOMS_RECORDS",
        "COMMERCIAL_RECORDS",
    }
    assert body["document_languages"][0]["languages"] == ["es"]
    for fact in (*body["calendar"], *body["retention"], *body["document_languages"]):
        assert (fact["status"], bool(fact["verify"])) == ("to_verify", True)
