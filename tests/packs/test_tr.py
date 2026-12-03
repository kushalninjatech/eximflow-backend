"""Türkiye pack (#79, ADR 0328): resolution and API, VKN and TCKN check digits, MERSIS, record
retention (VUK art. 253, TTK art. 82), calendar, residency and the pack's provenance.

Synthetic ids only. The literal vectors were computed with the algorithms of the cited guide
(Annex C of the Vergi Denetim Kurulu SBK guide) and cross-checked against python-stdnum's
independent `stdnum.tr.vkn` / `stdnum.tr.tckimlik`; the random ones use `_vkn_reference` and
`_tckn_reference`, transcribed from the guide, not from the pack's code.
"""

from __future__ import annotations

import random
import re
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
from app.core.setup_constants import TaxIdCheck, TaxIdStatus
from app.core.tenancy import TenantContext
from app.packs.base import TRADE_RECORD_TYPES, ChecksumStatus, TaxIdHolder
from app.packs.facts import RECORDS, FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack, has_deep_pack, list_packs, record_retention
from app.packs.tax_id_check import assess_tax_id
from app.packs.tr import PACK
from app.packs.tr.pack import (
    tckn_check_digits,
    validate_mersis,
    validate_tckn,
    validate_vkn,
    vkn_check_digit,
)
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_baseline import full_content
from tests.packs.pack_contents import problems

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
ACCESSED = re.compile(r"accessed \d{4}-\d{2}-\d{2}")
MEVZUAT = "https://www.mevzuat.gov.tr/MevzuatMetin/"

# Synthetic vectors (see the module docstring).
GOOD_VKN = ("1872446707", "0847047294", "9005932400")
GOOD_TCKN = ("47953679976", "78561981342", "99486358866")


def _vkn_reference(first9: str) -> str:
    """Annex C.1, as the guide writes it."""
    toplam = 0
    for i in range(9):
        t = (int(first9[i]) + (9 - i)) % 10
        if t == 0:
            toplam += t
        else:
            p = (t * (2 ** (9 - i))) % 9
            if p == 0:
                p = 9
            toplam += p
    return first9 + str((10 - (toplam % 10)) % 10)


def _tckn_reference(first9: str) -> str:
    """Annex C.2: h10 = (7 x odd-position sum - even-position sum) mod 10; h11 = sum of ten."""
    d = [int(x) for x in first9]
    h10 = ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10
    h11 = (sum(d) + h10) % 10
    return f"{first9}{h10}{h11}"


def _bump(value: str, at: int) -> str:
    return value[:at] + str((int(value[at]) + 1) % 10) + value[at + 1 :]


# --------------------------------------------------------------------------- AC1


class _Enabled:
    async def codes(self) -> list[str]:
        return ["TR"]


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="TR", timezone="Europe/Istanbul")


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def viewer(app: FastAPI, frozen: None) -> None:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    service = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )


@pytest.mark.usefixtures("viewer")
async def test_ac1_tr_resolves_and_endpoint(client: httpx.AsyncClient) -> None:
    pack = get_pack("TR")
    assert pack.code == "TR"
    assert pack is get_pack(" tr ") is PACK
    assert (pack.name, pack.default_currency, pack.fiscal_year_start_month) == (
        "Türkiye",
        "TRY",
        1,
    )
    assert has_deep_pack("TR")
    assert "TR" in {p.code for p in list_packs()}

    r = await client.get("/api/v1/country-packs/TR")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["name"], body["home"], body["enabled"]) == (
        "TR",
        "Türkiye",
        True,
        True,
    )
    assert {t["code"] for t in body["tax_ids"]} == {"VKN", "TCKN"}
    assert "MERSIS" in {r["code"] for r in body["registrations"]}
    assert {r["code"]: r["years"] for r in body["retention"]} == {
        "VUK_BOOKS_AND_DOCUMENTS": 5,
        "TTK_COMMERCIAL_RECORDS": 10,
    }
    assert body["residency"]["suggested_cells"] == ["eu-1"]
    assert body["calendar"][0]["holiday_country"] == "TR"
    assert all(fact["status"] == "to_verify" for fact in body["retention"])

    listed = await client.get("/api/v1/country-packs")
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert items[0]["code"] == "TR"  # the workspace's own pack comes first
    assert "TR" in {i["code"] for i in items}


def test_tr_tariff_and_types_follow_the_contract() -> None:
    assert PACK.tariff.name == "Türk Gümrük Tarife Cetveli (GTİP)"
    assert (PACK.tariff.import_digits, PACK.tariff.export_digits) == ((12,), (12,))
    vkn, tckn = PACK.tax_id_type("VKN"), PACK.tax_id_type("tckn")
    assert vkn is not None
    assert tckn is not None
    assert (vkn.name, vkn.holder, vkn.on_trade_documents) == (
        "Vergi Kimlik Numaras\u0131 (VKN)",
        TaxIdHolder.BUSINESS,
        True,
    )
    assert (tckn.name, tckn.holder, tckn.on_trade_documents) == (
        "T.C. Kimlik No (TCKN)",
        TaxIdHolder.INDIVIDUAL,
        False,
    )
    # Neither GİB nor NVİ publishes the algorithm: unofficial, so a mismatch warns.
    assert vkn.checksum is tckn.checksum is ChecksumStatus.UNOFFICIAL


# --------------------------------------------------------------------------- AC2


@pytest.mark.parametrize("value", GOOD_VKN)
def test_ac2_vkn_check_digit(value: str) -> None:
    """A VKN with the right check digit validates; changing any digit fails the check digit."""
    assert vkn_check_digit(value[:9]) == int(value[9])
    ok = validate_vkn(f" {value[:3]} {value[3:6]} {value[6:]} ")
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())
    a = assess_tax_id("TR", "VKN", value)
    assert (a.status, a.check, a.issue) == (
        TaxIdStatus.FORMAT_CHECKED,
        TaxIdCheck.UNOFFICIAL_CHECK_DIGIT,
        None,
    )

    for at in range(10):
        changed = _bump(value, at)
        assert vkn_check_digit(changed[:9]) != int(changed[9]), changed
        bad = validate_vkn(changed)
        assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM], changed
        warned = assess_tax_id("TR", "VKN", changed)
        assert warned.issue is not None
        assert warned.issue.code is ValidationCode.TAX_ID_CHECKSUM
        assert warned.issue.severity.value == "warning"


def test_ac2_vkn_matches_the_cited_algorithm_on_random_bodies() -> None:
    rng = random.Random("TR-VKN")
    for _ in range(500):
        expected = _vkn_reference("".join(rng.choices("0123456789", k=9)))
        assert str(vkn_check_digit(expected[:9])) == expected[9]
        assert validate_vkn(expected).warnings == ()


@pytest.mark.parametrize("raw", ["", "187244670", "18724467071", "18724467O7"])
def test_vkn_of_the_wrong_shape_is_refused(raw: str) -> None:
    r = validate_vkn(raw)
    assert not r.ok
    assert r.code in (ValidationCode.REQUIRED, ValidationCode.TAX_ID_FORMAT)


# --------------------------------------------------------------------------- AC3


@pytest.mark.parametrize("value", GOOD_TCKN)
def test_ac3_tckn_check_digits(value: str) -> None:
    """Both check digits pass; a leading 0 is refused; a wrong check digit fails the check."""
    assert tckn_check_digits(value[:9]) == value[9:]
    ok = validate_tckn(value)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())

    leading_zero = validate_tckn("0" + value[1:])
    assert not leading_zero.ok
    assert leading_zero.code is ValidationCode.TAX_ID_FORMAT
    assert assess_tax_id("TR", "TCKN", "0" + value[1:]).status is TaxIdStatus.INVALID

    for at in (9, 10):  # the 10th, then the 11th digit
        changed = _bump(value, at)
        bad = validate_tckn(changed)
        assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM], changed
        warned = assess_tax_id("TR", "TCKN", changed)
        assert warned.check is TaxIdCheck.UNOFFICIAL_CHECK_DIGIT
        assert warned.issue is not None
        assert warned.issue.code is ValidationCode.TAX_ID_CHECKSUM


def test_ac3_tckn_matches_the_cited_algorithm_on_random_bodies() -> None:
    rng = random.Random("TR-TCKN")
    for _ in range(500):
        body = str(rng.randint(1, 9)) + "".join(rng.choices("0123456789", k=8))
        expected = _tckn_reference(body)
        assert body + tckn_check_digits(body) == expected
        assert validate_tckn(expected).warnings == ()


def test_mersis_is_sixteen_digits_without_a_check_digit() -> None:
    reg = PACK.registration_type("mersis")
    assert reg is not None
    assert reg.validate("0123-4567-8901-2345").value == "0123456789012345"
    assert validate_mersis("0123456789012345").warnings == ()
    for raw in ("012345678901234", "01234567890123456", "ABCD456789012345"):
        assert PACK.validate_registration("MERSIS", raw).code is ValidationCode.TAX_ID_FORMAT


# --------------------------------------------------------------------------- AC4


def _kept_until(start: StartEvent, years: int, record_day: date) -> date:
    """The last day the law keeps a record, read from the row's start event and years. No core
    code evaluates `StartEvent` yet, so this is the test's reading of the statute (the oracle the
    deletion rule, `RecordRetention.retain_until`, is checked against below)."""
    assert start is StartEvent.END_OF_CALENDAR_YEAR
    return date(record_day.year + years, 12, 31)


def _every_day(first: date, last: date) -> Iterator[date]:
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def test_ac4_retention_vuk_and_ttk() -> None:
    rows = {r.code: r for r in PACK.retention}
    assert set(rows) == {"VUK_BOOKS_AND_DOCUMENTS", "TTK_COMMERCIAL_RECORDS"}

    vuk, ttk = rows["VUK_BOOKS_AND_DOCUMENTS"], rows["TTK_COMMERCIAL_RECORDS"]
    assert (vuk.years, vuk.start) == (5, StartEvent.END_OF_CALENDAR_YEAR)
    assert "art. 253" in vuk.legal_basis
    assert (ttk.years, ttk.start) == (10, StartEvent.END_OF_CALENDAR_YEAR)
    assert "art. 82" in ttk.legal_basis
    for row, law in ((vuk, "1.4.213.pdf"), (ttk, "1.5.6102.pdf")):
        assert row.status is FactStatus.TO_VERIFY
        assert row.provenance.verify
        assert MEVZUAT + law in row.provenance.sources
        assert set(row.document_types) == TRADE_RECORD_TYPES
        assert row.direction is None

    # VUK art. 253: five years from 1 Jan of the year after the record's year.
    invoice = date(2026, 3, 15)
    assert _kept_until(vuk.start, vuk.years, invoice) == date(2031, 12, 31)
    assert "31 December 2031" in vuk.notes[0]
    # TTK art. 82(5)-(6): ten years from the end of the record's calendar year.
    assert _kept_until(ttk.start, ttk.years, invoice) == date(2036, 12, 31)

    rule = record_retention("TR")
    assert rule is PACK.record_retention
    # `retain_until` counts from the issue date, the law from the end of the calendar year: one
    # more year than the longest row covers it (pack.py, `_RECORD_RETENTION`).
    assert rule.years == max(r.years for r in PACK.retention) + 1 == 11
    assert rule.document_types == TRADE_RECORD_TYPES
    assert rule.sources
    assert all(s.startswith(MEVZUAT) for s in rule.sources)
    assert rule.retain_until("CI", invoice) == date(2037, 3, 15)
    assert rule.retain_until("PO", invoice) is None
    assert record_retention("tr") is rule


def test_ac4_deletion_never_releases_a_record_before_the_law_does() -> None:
    """For every issue date (leap days and year ends included), the date a deleted workspace
    keeps a trade document to is on or after the end of every TR retention row."""
    rule = record_retention("TR")
    for issued in _every_day(date(2026, 1, 1), date(2028, 12, 31)):
        for doc in sorted(TRADE_RECORD_TYPES):
            kept = rule.retain_until(doc, issued)
            assert kept is not None, (doc, issued)
            for row in PACK.retention:
                assert kept >= _kept_until(row.start, row.years, issued), (row.code, issued)
            # Never more than a year past the longest row.
            assert kept <= date(issued.year + 11, 12, 31)
    assert rule.retain_until("CI", date(2026, 12, 31)) == date(2037, 12, 31)
    assert rule.retain_until("CI", date(2028, 2, 29)) == date(2039, 2, 28)


def test_calendar_residency_and_languages() -> None:
    (cal,) = PACK.calendar
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "TR")
    assert PACK.calendar_on(date(2026, 12, 3)) is cal

    assert PACK.residency is not None
    assert PACK.residency.suggested_cells == ("eu-1",)
    (transfers,) = PACK.residency.rules
    assert transfers.code == "KVKK_TRANSFERS_ABROAD"
    assert "art. 9" in transfers.legal_basis
    assert transfers.tenant_duty is not None
    assert "five business days" in transfers.tenant_duty
    assert transfers.effective_from == date(2024, 6, 1)
    assert not transfers.in_force(date(2024, 5, 31))
    assert transfers.in_force(date(2026, 12, 3))

    (books,) = PACK.document_languages
    assert (books.document, books.languages) == (RECORDS, ("tr",))
    assert books.translations_allowed


# --------------------------------------------------------------------------- AC5


def test_ac5_tr_contents_clean() -> None:
    assert problems(PACK) == []
    facts = list(PACK.keyed_facts())
    assert len(facts) == 5
    for key, fact in facts:
        p = fact.provenance
        assert fact.status is FactStatus.TO_VERIFY, key
        assert p.verify, key
        assert p.verify.strip(), key
        assert any(s.startswith("https://") for s in p.sources), key
        assert any(ACCESSED.fullmatch(s) for s in p.sources), key
    # Not Deep yet (customs, KDV, proceeds come in later tickets): identity checks only.
    assert not full_content(PACK)

    # Every TR datum to verify has its register entry (the full check is `make
    # verify-report-check` / tests/scripts/test_verify_report.py).
    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    tr_data = [d for d in vr.unverified_data() if d.country == "TR"]
    assert {d.key for d in tr_data} == {f"pack:TR:{key}" for key, _ in facts}
    assert {d.key for d in tr_data} <= anchored
    assert {i.country for i in register.items if i.id.startswith("TR-")} == {"TR"}
