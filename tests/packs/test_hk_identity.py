"""Hong Kong pack, identity and records (#48): the BRN, the profits tax file number, the BR
certificate and dutiable commodities licences with expiry reminders, record retention, residency,
record languages and the business calendar. Synthetic numbers only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import holidays
import pytest

from app.core import clock
from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.tenancy import TenantContext
from app.models.company import CompanyRegistration
from app.packs.base import ChecksumStatus
from app.packs.facts import RECORDS, FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.hk import PACK
from app.packs.hk.facts import GENERAL_HOLIDAYS_2026, GENERAL_HOLIDAYS_2027, RECORD_KEEPING
from app.packs.hk.identity import validate_brn, validate_profits_tax_file
from app.packs.registry import get_pack
from app.schemas.company import RegistrationCreate
from app.services.calendars.business_days import calendar_for
from app.services.company_service import CompanyService
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

# GovHK "General holidays for 2026 / 2027" (read 2026-12-10), Sundays aside.
OFFICIAL_2026 = {
    date(2026, 1, 1), date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19),
    date(2026, 4, 3), date(2026, 4, 4), date(2026, 4, 6), date(2026, 4, 7),
    date(2026, 5, 1), date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 1),
    date(2026, 9, 26), date(2026, 10, 1), date(2026, 10, 19), date(2026, 12, 25),
    date(2026, 12, 26),
}  # fmt: skip
OFFICIAL_2027 = {
    date(2027, 1, 1), date(2027, 2, 6), date(2027, 2, 8), date(2027, 2, 9),
    date(2027, 3, 26), date(2027, 3, 27), date(2027, 3, 29), date(2027, 4, 5),
    date(2027, 5, 1), date(2027, 5, 13), date(2027, 6, 9), date(2027, 7, 1),
    date(2027, 9, 16), date(2027, 10, 1), date(2027, 10, 8), date(2027, 12, 25),
    date(2027, 12, 27),
}  # fmt: skip
GOOD_FRIDAYS = {date(2026, 4, 3), date(2026, 4, 4), date(2027, 3, 26), date(2027, 3, 27)}


# ---------------------------------------------------------------------------------------------
# Fakes for the registrations service: just enough to run `create_registration` end to end.


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="HK", timezone="Asia/Hong_Kong")


class _Registrations:
    def __init__(self) -> None:
        self.rows: list[CompanyRegistration] = []

    async def live_of_type(
        self,
        country: str,
        type_code: str,
        *,
        exclude: uuid.UUID | None = None,
        entity_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[CompanyRegistration]:
        return [
            r
            for r in self.rows
            if r.country == country and r.type_code == type_code and r.id != exclude
        ]

    async def document_exists(self, _document_id: uuid.UUID) -> bool:
        return True

    async def add(self, reg: CompanyRegistration) -> CompanyRegistration:
        reg.id = uuid.uuid4()
        reg.version = 1
        reg.archived_at = None
        reg.created_at = reg.updated_at = clock.now()
        self.rows.append(reg)
        return reg


class _Timers:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def schedule(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(status="pending")

    async def flush(self) -> None:
        return None


class _Log:
    async def record(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def append(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _company_service(registrations: _Registrations, timers: _Timers) -> CompanyService:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    return CompanyService(
        ctx,
        tenants=_Tenants(),  # type: ignore[arg-type]
        registrations=registrations,  # type: ignore[arg-type]
        timers=timers,  # type: ignore[arg-type]
        audit=_Log(),  # type: ignore[arg-type]
        events=_Log(),  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]  # registrations store no files
        scanner=None,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------------------------
# AC1: BRN


@pytest.mark.parametrize(
    ("raw", "value"),
    [("12345678", "12345678"), ("1234-5678", "12345678"), (" 1234 5678 ", "12345678")],
)
def test_ac1_brn(raw: str, value: str) -> None:
    ok = validate_brn(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())
    assert get_pack("HK").validate_tax_id("BRN", raw).value == value


@pytest.mark.parametrize("raw", ["1234567", "123456789", "1234567A", "ABCDEFGH"])
def test_ac1_brn_bad_shapes(raw: str) -> None:
    bad = validate_brn(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert bad.errors[0].params["hint"] == "8 digits"


def test_ac1_brn_tax_id_type() -> None:
    blank = validate_brn("  ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    brn = PACK.tax_id_type("brn")
    assert brn is not None
    assert (brn.name, brn.hint, brn.checksum) == (
        "Business Registration Number",
        "8 digits",
        ChecksumStatus.NONE,
    )
    assert brn.on_trade_documents
    # "No published check digit": a register entry until a real pack may state a NoRule.
    assert brn.validator("12345679").ok  # any 8 digits; no check digit to fail


# ---------------------------------------------------------------------------------------------
# AC2: profits tax file number


def test_ac2_profits_tax_file() -> None:
    ok = validate_profits_tax_file("01/23456789")
    assert (ok.ok, ok.value) == (True, "01/23456789")
    assert validate_profits_tax_file(" 01 / 23456789 ").value == "01/23456789"
    assert PACK.validate_registration("profits_tax_file", "01/23456789").ok
    for raw in ("1/23456789", "01/2345678", "01/234567890", "01/2345678A", "0123456789"):
        bad = validate_profits_tax_file(raw)
        assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT), raw
    blank = validate_profits_tax_file("")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)


# ---------------------------------------------------------------------------------------------
# AC3: registrations, and expiry reminders through the registrations service


async def test_ac3_registrations_and_expiry() -> None:
    pack = get_pack("HK")
    types = {r.code: r for r in pack.registrations}
    assert {"BR_CERTIFICATE", "PROFITS_TAX_FILE", "DUTIABLE_COMMODITIES_LICENCE"} <= set(types)
    assert types["BR_CERTIFICATE"].expires
    assert not types["BR_CERTIFICATE"].multiple
    assert not types["PROFITS_TAX_FILE"].expires
    assert types["DUTIABLE_COMMODITIES_LICENCE"].expires
    assert types["DUTIABLE_COMMODITIES_LICENCE"].multiple
    assert pack.registration_type("BRN") is not None  # the tax id is a registration too

    registrations, timers = _Registrations(), _Timers()
    service = _company_service(registrations, timers)
    with clock.frozen_at(NOW):
        with pytest.raises(UnprocessableError) as no_expiry:
            await service.create_registration(
                RegistrationCreate(type_code="BR_CERTIFICATE", number="12345678-000-12-26-A")
            )
        assert (no_expiry.value.details or {})["code"] == "registration_expiry_required"
        cert = await service.create_registration(
            RegistrationCreate(
                type_code="BR_CERTIFICATE",
                number="12345678-000-12-26-A",
                valid_to=date(2027, 12, 9),
            )
        )
        liquor = await service.create_registration(
            RegistrationCreate(
                type_code="DUTIABLE_COMMODITIES_LICENCE",
                number="SYN-DC-0001",
                valid_to=date(2027, 6, 30),
            )
        )
        warehouse = await service.create_registration(
            RegistrationCreate(
                type_code="DUTIABLE_COMMODITIES_LICENCE",
                number="SYN-DC-0002",
                valid_to=date(2027, 9, 30),
            )
        )
        tax_file = await service.create_registration(
            RegistrationCreate(type_code="PROFITS_TAX_FILE", number="01/12345678")
        )
    for reg in (cert, liquor, warehouse):
        reminders = [c for c in timers.calls if c["subject_id"] == reg.id]
        assert reminders, reg.type_code
        assert all(c["kind"] == "registration.expiry" for c in reminders)
        assert all(c["payload"]["valid_to"] == reg.valid_to.isoformat() for c in reminders)  # type: ignore[union-attr]
    assert not [c for c in timers.calls if c["subject_id"] == tax_file.id]


# ---------------------------------------------------------------------------------------------
# AC4: retention, residency, record languages, calendar


def test_ac4_records_residency_calendar() -> None:
    pack = get_pack("HK")
    (business,) = [r for r in pack.retention if r.code == "BUSINESS_RECORDS"]
    assert business.years == 7
    assert business.start is StartEvent.ISSUE
    assert "s.51C" in business.legal_basis
    assert {"CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"} <= set(business.document_types)
    assert any("losses" in n for n in business.notes)
    assert RECORD_KEEPING in business.provenance.sources

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pdpo,) = [r for r in pack.residency.rules if r.code == "PDPO_TRANSFERS"]
    assert not pdpo.records_in_country
    assert "s.33" in pdpo.legal_basis

    (records,) = [d for d in pack.document_languages if d.document == RECORDS]
    assert set(records.languages) == {"en", "zh"}

    cal = pack.calendar_on(date(2026, 12, 10))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "HK")
    assert {GENERAL_HOLIDAYS_2026, GENERAL_HOLIDAYS_2027} <= set(cal.provenance.sources)
    assert any("Good Friday" in n for n in cal.notes)


@pytest.mark.parametrize(("year", "official"), [(2026, OFFICIAL_2026), (2027, OFFICIAL_2027)])
def test_ac4_calendar_matches_official_holidays(year: int, official: set[date]) -> None:
    """The holidays package's HK general holidays equal GovHK's list; the calendar the core
    reads (the package's default `public` category) has every one but Good Friday and the day
    following, a gap the calendar fact states (register HK-CALENDAR). Pinned exactly: when
    follow-up #818 (PackCalendar holiday categories) lands, this fails and is updated."""
    general = holidays.country_holidays("HK", years=year, categories=("optional",))
    assert set(general) == official
    hk = calendar_for("HK", date(year, 6, 1))
    assert hk.calendar_known
    assert hk.holidays_known
    assert hk.weekend == frozenset({5, 6})
    working_day_holidays = {d for d in official if d.weekday() < 5}
    missed = {d for d in working_day_holidays if hk.is_business_day(d)}
    assert missed == {d for d in GOOD_FRIDAYS if d.year == year and d.weekday() < 5}
    assert not hk.is_business_day(date(year, 1, 1))


# ---------------------------------------------------------------------------------------------
# AC5: provenance for every datum


def test_ac5_every_fact_has_provenance() -> None:
    pack = get_pack("HK")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:BUSINESS_RECORDS",
        "calendar",
        "residency:PDPO_TRANSFERS",
        "document_language:RECORDS",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:HK:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "HK-BRN-SHAPE",
        "HK-PROFITS-TAX-FILE",
        "HK-BR-CERTIFICATE",
        "HK-DUTIABLE-COMMODITIES-LICENCE",
        "HK-CUSTOMS-RECORDS",
        "HK-INVOICE-NUMBERING",
    } <= ids
