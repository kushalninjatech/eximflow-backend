"""Bangladesh pack, identity and records (#262): e-TIN, BIN, ERC/IRC registrations with expiry
reminders, 5-year retention incl. customs documents, residency and the calendar. Synthetic numbers
only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import clock
from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.tenancy import TenantContext
from app.models.company import CompanyRegistration
from app.packs.base import ChecksumStatus
from app.packs.bd.identity import validate_bin, validate_etin
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack
from app.schemas.company import RegistrationCreate
from app.services.calendars.business_days import calendar_for
from app.services.company_service import CompanyService
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="BD", timezone="Asia/Dhaka")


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
# AC1: tax ids


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("123456789012", "123456789012"),
        ("1234-5678-9012", "123456789012"),
        (" 123 456 789 012 ", "123456789012"),
        ("000000000001", "000000000001"),
        ("999999999999", "999999999999"),
    ],
)
def test_ac1_tax_ids(raw: str, value: str) -> None:
    ok = validate_etin(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())
    assert get_pack("BD").validate_tax_id("ETIN", raw).value == value


@pytest.mark.parametrize(
    "raw", ["12345678901", "1234567890123", "12345678901A", "ABCDEFGHIJKL", "12345678901234"]
)
def test_ac1_etin_bad_shapes(raw: str) -> None:
    bad = validate_etin(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert bad.errors[0].params["hint"] == "12 digits"


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("000123456-0101", "0001234560101"),
        ("0001234560101", "0001234560101"),
        (" 0001 2345 60101 ", "0001234560101"),
        ("1234567890123", "1234567890123"),
        ("123456789", "123456789"),  # the older 9-digit form
    ],
)
def test_ac1_bin(raw: str, value: str) -> None:
    ok = validate_bin(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())


@pytest.mark.parametrize(
    "raw", ["12345678", "12345678901", "00012345601011", "00012345601AB", "1234567890"]
)
def test_ac1_bin_bad_shapes(raw: str) -> None:
    bad = validate_bin(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert bad.errors[0].params["hint"] == "13 digits (9 + 4)"


def test_ac1_tax_id_types_have_no_check_digit() -> None:
    pack = get_pack("BD")
    for code in ("BIN", "ETIN"):
        t = pack.tax_id_type(code)
        assert t is not None
        assert t.checksum is ChecksumStatus.NONE  # no published algorithm: never blocks
        assert t.on_trade_documents
    blank = validate_etin("")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)


# ---------------------------------------------------------------------------------------------
# AC2: ERC and IRC with expiry reminders through the registrations service


async def test_ac2_erc_irc_expiry() -> None:
    pack = get_pack("BD")
    types = {r.code: r for r in pack.registrations}
    assert {"ERC", "IRC"} <= set(types)
    assert types["ERC"].expires
    assert types["IRC"].expires
    assert pack.registration_type("BIN") is not None  # tax ids are registrations too

    registrations, timers = _Registrations(), _Timers()
    service = _company_service(registrations, timers)
    with clock.frozen_at(NOW):
        with pytest.raises(UnprocessableError) as no_expiry:
            await service.create_registration(
                RegistrationCreate(type_code="ERC", number="SYN-ERC-0001")
            )
        assert (no_expiry.value.details or {})["code"] == "registration_expiry_required"
        erc = await service.create_registration(
            RegistrationCreate(type_code="ERC", number="SYN-ERC-0001", valid_to=date(2027, 12, 31))
        )
        irc = await service.create_registration(
            RegistrationCreate(type_code="IRC", number="SYN-IRC-0001", valid_to=date(2028, 6, 30))
        )
    for reg in (erc, irc):
        reminders = [c for c in timers.calls if c["subject_id"] == reg.id]
        assert reminders, reg.type_code
        assert all(c["kind"] == "registration.expiry" for c in reminders)
        assert all(c["payload"]["valid_to"] == reg.valid_to.isoformat() for c in reminders)  # type: ignore[union-attr]


# ---------------------------------------------------------------------------------------------
# AC3: retention, residency, calendar, provenance


def test_ac3_records_calendar() -> None:
    pack = get_pack("BD")
    (vat,) = [r for r in pack.retention if r.code == "VAT_RECORDS"]
    assert vat.years == 5
    assert vat.start is StartEvent.END_OF_CALENDAR_YEAR  # the Act names no start: never earlier
    assert "s.107" in vat.legal_basis
    assert "customs documentation" in vat.legal_basis
    assert {"CUSTOMS_DEC", "CI"} <= set(vat.document_types)
    assert vat.provenance.verify is not None
    assert "start" in vat.provenance.verify

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("in-1",)
    (pdp,) = pack.residency.rules
    assert pdp.code == "PDP_ORDINANCE_LOCALISATION"
    assert pdp.provenance.status is FactStatus.TO_VERIFY

    cal = pack.calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert cal.weekend == (Weekday.FRI, Weekday.SAT)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "BD")
    assert cal.provenance.status is FactStatus.TO_VERIFY


@pytest.mark.parametrize("year", [2026, 2027])
def test_ac3_calendar_includes_required_dates(year: int) -> None:
    bd = calendar_for("BD", date(year, 6, 1))
    assert bd.calendar_known
    assert bd.holidays_known
    assert bd.weekend == frozenset({4, 5})
    for month, day in ((2, 21), (3, 26), (5, 1), (8, 5), (12, 16)):
        assert bd.holiday_name(date(year, month, day)) is not None, (month, day)
        assert not bd.is_business_day(date(year, month, day))


def test_ac3_every_fact_has_provenance() -> None:
    pack = get_pack("BD")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {"retention:VAT_RECORDS", "calendar", "residency:PDP_ORDINANCE_LOCALISATION"}
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:BD:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "BD-ETIN-BIN-SHAPE",
        "BD-ERC-IRC",
        "BD-VAT-RECORD-RETENTION",
        "BD-PDP-LOCALISATION",
        "BD-CALENDAR",
        "BD-INVOICE-NUMBERING",
    } <= ids
