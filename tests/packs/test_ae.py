"""United Arab Emirates pack, identity and record keeping (#113): per-emirate customs client codes,
trade licences, the Saturday-Sunday calendar, tax and corporate-tax retention, record languages.
Synthetic numbers only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.exceptions import ConflictError, UnprocessableError
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.models.company import CompanyRegistration
from app.packs.ae import PACK
from app.packs.ae.facts import (
    ACCESSED,
    CT_LAW,
    PUBLIC_HOLIDAYS,
    TAX_PERIOD_CHANGE,
    TP_REGULATION,
    WORKING_WEEK,
)
from app.packs.ae.registrations import EMIRATES, SOURCES
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    ISO_SUBDIVISION,
    FactStatus,
    HolidaySource,
    StartEvent,
    Weekday,
)
from app.packs.registry import get_pack, record_retention
from app.schemas.auth import CurrentUser
from app.schemas.company import RegistrationCreate
from app.services.calendars.business_days import calendar_for
from app.services.company_service import CompanyService
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from tests.packs.pack_contents import problems

PACKS_URL = "/api/v1/country-packs"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------------------------
# Fakes for the registrations service: just enough to run `create_registration` end to end.


class _Tenants:
    def __init__(self, country: str) -> None:
        self._tenant = SimpleNamespace(country=country, timezone="Asia/Dubai")

    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return self._tenant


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
            if r.country == country
            and r.type_code == type_code
            and r.archived_at is None
            and r.id != exclude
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
        self.keys: list[str] = []

    async def schedule(self, **kwargs: Any) -> Any:
        self.keys.append(kwargs["dedupe_key"])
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
        tenants=_Tenants("AE"),  # type: ignore[arg-type]
        registrations=registrations,  # type: ignore[arg-type]
        timers=timers,  # type: ignore[arg-type]
        audit=_Log(),  # type: ignore[arg-type]
        events=_Log(),  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]  # registrations store no files
        scanner=None,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------------------------
# AC1: customs client codes are multiple, expiring and scoped by emirate


def test_ac1_customs_client_codes_per_emirate_pack_level() -> None:
    code = PACK.registration_type("customs_client_code")
    assert code is not None
    assert code.name == "Customs client code (per emirate)"
    assert code.multiple
    assert code.expires
    assert not code.on_trade_documents
    assert code.validator is None  # no published shape: kept as issued
    assert "scope" in code.hint
    assert "AE-DU" in code.hint
    # The scope vocabulary: the seven emirates, ISO 3166-2:AE.
    assert set(EMIRATES) == {"AE-AZ", "AE-AJ", "AE-DU", "AE-FU", "AE-RK", "AE-SH", "AE-UQ"}
    assert all(ISO_SUBDIVISION.fullmatch(c) and c.startswith("AE-") for c in EMIRATES)
    assert (EMIRATES["AE-DU"], EMIRATES["AE-AZ"]) == ("Dubai", "Abu Dhabi")
    assert SOURCES
    assert all(s.startswith("https://") for s in SOURCES)
    assert PACK.validate_registration("CUSTOMS_CLIENT_CODE", "  AE-1000001 ").value == "AE-1000001"
    assert PACK.validate_registration("CUSTOMS_CLIENT_CODE", " ").code is ValidationCode.REQUIRED
    too_long = PACK.validate_registration("CUSTOMS_CLIENT_CODE", "9" * 65)
    assert too_long.code is ValidationCode.TAX_ID_FORMAT
    assert [t.code for t in PACK.registration_types()] == [
        "CUSTOMS_CLIENT_CODE",
        "TRADE_LICENCE",
        "TRN",
        "OTHER",
    ]


async def test_ac1_customs_client_codes_per_emirate() -> None:
    """Through the registrations service: a Dubai and an Abu Dhabi code are held at once, each
    with its emirate as scope and its own expiry reminders; the TRN stays single."""
    registrations, timers = _Registrations(), _Timers()
    service = _company_service(registrations, timers)
    with clock.frozen_at(NOW):
        dubai = await service.create_registration(
            RegistrationCreate(
                type_code="customs_client_code",
                number="AE-1000001",
                scope="AE-DU",
                issuer="Dubai Customs",
                valid_to=date(2027, 6, 30),
            )
        )
        abu_dhabi = await service.create_registration(
            RegistrationCreate(
                type_code="CUSTOMS_CLIENT_CODE",
                number="ATLP-SYNTH-0042",
                scope="AE-AZ",
                issuer="Abu Dhabi Customs",
                valid_to=date(2027, 3, 31),
            )
        )
    assert (dubai.country, dubai.type_code, dubai.scope) == ("AE", "CUSTOMS_CLIENT_CODE", "AE-DU")
    assert dubai.type_name == "Customs client code (per emirate)"
    assert (abu_dhabi.scope, abu_dhabi.number) == ("AE-AZ", "ATLP-SYNTH-0042")
    assert {r.scope for r in registrations.rows} == {"AE-DU", "AE-AZ"}
    # The emirate scope is a hint only: `RegistrationType` has no scope vocabulary (base.py), so
    # the service stores what it is given and does not refuse a missing or unknown emirate.
    # Both expire, so both get renewal reminders (60, 30, 7, 0 days before).
    assert sum(str(dubai.id) in k for k in timers.keys) == 4
    assert sum(str(abu_dhabi.id) in k for k in timers.keys) == 4

    with clock.frozen_at(NOW):
        # The same code twice is a duplicate, not a second emirate.
        with pytest.raises(ConflictError) as dup:
            await service.create_registration(
                RegistrationCreate(
                    type_code="CUSTOMS_CLIENT_CODE",
                    number="AE-1000001",
                    scope="AE-SH",
                    valid_to=date(2027, 6, 30),
                )
            )
        assert (dup.value.details or {})["code"] == "registration_duplicate"
        # An expiring registration needs its expiry date.
        with pytest.raises(UnprocessableError) as no_expiry:
            await service.create_registration(
                RegistrationCreate(
                    type_code="CUSTOMS_CLIENT_CODE", number="AE-1000002", scope="AE-SH"
                )
            )
        assert (no_expiry.value.details or {})["code"] == "registration_expiry_required"
        # By contrast the TRN is single: a second live one is refused.
        await service.create_registration(
            RegistrationCreate(type_code="TRN", number="100000000000003")
        )
        with pytest.raises(ConflictError) as single:
            await service.create_registration(
                RegistrationCreate(type_code="TRN", number="100000000000011")
            )
        assert (single.value.details or {})["code"] == "registration_single"


# ---------------------------------------------------------------------------------------------
# AC2: trade licence


async def test_ac2_trade_licence_expires() -> None:
    licence = PACK.registration_type("TRADE_LICENCE")
    assert licence is not None
    assert licence.name == "Trade licence (DED or free-zone authority)"
    assert licence.expires
    assert licence.multiple  # a mainland and a free-zone licence at once
    assert licence.validator is None
    assert PACK.validate_registration("trade_licence", " 1234567 ").value == "1234567"

    registrations, timers = _Registrations(), _Timers()
    service = _company_service(registrations, timers)
    with clock.frozen_at(NOW):
        with pytest.raises(UnprocessableError) as no_expiry:
            await service.create_registration(
                RegistrationCreate(type_code="TRADE_LICENCE", number="SYN-DED-0001")
            )
        assert (no_expiry.value.details or {})["code"] == "registration_expiry_required"
        mainland = await service.create_registration(
            RegistrationCreate(
                type_code="TRADE_LICENCE",
                number="SYN-DED-0001",
                issuer="Dubai DET",
                valid_to=date(2027, 12, 3),
            )
        )
        free_zone = await service.create_registration(
            RegistrationCreate(
                type_code="TRADE_LICENCE",
                number="SYN-FZ-0002",
                issuer="Free-zone authority",
                valid_to=date(2027, 9, 1),
            )
        )
    assert (mainland.valid_to, free_zone.valid_to) == (date(2027, 12, 3), date(2027, 9, 1))
    assert sum(str(mainland.id) in k for k in timers.keys) == 4


# ---------------------------------------------------------------------------------------------
# AC3: Saturday-Sunday weekend since 2022


def test_ac3_weekend_sat_sun() -> None:
    (cal,) = PACK.calendar
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "AE")
    assert cal.effective_from == date(2022, 1, 1)
    assert cal.status is FactStatus.TO_VERIFY
    assert WORKING_WEEK in cal.provenance.sources
    assert PUBLIC_HOLIDAYS in cal.provenance.sources  # the official list, beside python-holidays
    assert any("Sharjah" in n for n in cal.notes)
    assert PACK.calendar_on(date(2026, 12, 4)) is cal
    assert PACK.calendar_on(date(2021, 12, 31)) is None  # before the change: not stated

    uae = calendar_for("AE", date(2026, 12, 4))
    assert uae.calendar_known
    assert uae.holidays_known
    assert uae.weekend == frozenset({5, 6})  # Saturday, Sunday
    assert uae.is_business_day(date(2026, 12, 4))  # a Friday
    assert not uae.is_business_day(date(2026, 12, 5))  # Saturday
    assert not uae.is_business_day(date(2026, 12, 6))  # Sunday
    assert not uae.is_business_day(date(2026, 12, 2))  # National Day (python-holidays AE)
    assert uae.add_business_days(date(2026, 12, 4), 1) == date(2026, 12, 7)


# ---------------------------------------------------------------------------------------------
# AC4: retention rows, and the longest one drives workspace deletion


def test_ac4_retention_longest() -> None:
    rows = {r.code: r for r in PACK.retention}
    assert list(rows) == ["TAX_RECORDS", "CORPORATE_TAX_RECORDS"]
    tax, ct = rows["TAX_RECORDS"], rows["CORPORATE_TAX_RECORDS"]

    assert tax.years == 5
    # The end of the tax period has no StartEvent: counted from the period's filing deadline,
    # which is never earlier (as ADR 0329 for SA); the source's words stay in the notes.
    assert tax.start is StartEvent.FILING_DEADLINE
    assert "following the tax period" in tax.notes[0]
    assert "art. 3(1)(a)" in tax.legal_basis
    assert tax.provenance.sources[0] == TP_REGULATION

    assert ct.years == 7
    # The end of the tax period has no StartEvent, and a tax period may run past the close of a
    # 12-month financial year (art. 58): counted from the return's filing deadline (art. 53(1)).
    assert ct.start is StartEvent.FILING_DEADLINE
    assert "following the end of the tax period" in ct.notes[0]
    assert ct.legal_basis == "Federal Decree-Law No. 47 of 2022 (Corporate Tax) art. 56(1)"
    assert ct.provenance.sources[0] == CT_LAW
    assert TAX_PERIOD_CHANGE in ct.provenance.sources

    for row in (tax, ct):
        assert row.status is FactStatus.TO_VERIFY
        assert set(row.document_types) == TRADE_RECORD_TYPES
        assert row.direction is None

    longest = max(PACK.retention, key=lambda r: r.years)
    assert longest is ct
    rule = record_retention("AE")
    assert rule is PACK.record_retention
    assert rule is not record_retention(None)
    assert rule.years >= record_retention(None).years
    assert rule.document_types == frozenset(ct.document_types)
    assert "art. 56" in rule.basis
    assert rule.sources == (CT_LAW, TP_REGULATION, TAX_PERIOD_CHANGE)
    # The sourced worst case, counted from issue: a record made on the first day of the longest
    # tax period the FTA may approve (extended to 18 months, FTA Decision 5/2023) is kept at least
    # 7 years after that period ends (art. 56(1)).
    first_day, period_end = date(2026, 1, 1), date(2027, 6, 30)
    for doc in ("CI", "CUSTOMS_DEC"):
        kept = rule.retain_until(doc, first_day)
        assert kept is not None
        assert kept >= period_end.replace(year=period_end.year + longest.years)
    # A 12-month period (art. 57) is covered too.
    kept = rule.retain_until("CI", date(2026, 1, 1))
    assert kept is not None
    assert kept >= date(2026 + longest.years, 12, 31)
    assert rule.retain_until("QUOTATION", date(2026, 1, 1)) is None

    # Art. 5 of the regulation lets the FTA ask for an Arabic translation; it sets no language
    # records must be kept in, so no rule is modelled (register entry AE-RECORDS-LANGUAGE).
    assert PACK.document_languages == ()
    assert PACK.fiscal_year_start_month == 1


# ---------------------------------------------------------------------------------------------
# AC5: contents clean, every fact sourced and to verify, and the endpoint shows them


class _Enabled:
    async def codes(self) -> list[str]:
        return []


@pytest.fixture
def ae_home(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants("AE"),  # type: ignore[arg-type]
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


async def test_ac5_ae_contents_and_endpoint(client: httpx.AsyncClient, ae_home: None) -> None:
    pack = get_pack("AE")
    assert pack is PACK
    assert problems(pack) == []
    # #113's keys are present; later AE tickets (#114 customs value, #126 VAT) add keys of their own.
    assert {k for k, _ in pack.keyed_facts()} >= {
        "e_invoice:UAE_E_INVOICE",
        "retention:TAX_RECORDS",
        "retention:CORPORATE_TAX_RECORDS",
        "calendar:2022-01-01..",
    }
    for key, fact in pack.keyed_facts():
        if key == "e_invoice:UAE_E_INVOICE":  # existing, verified on the decisions
            assert fact.status is FactStatus.VERIFIED
            continue
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY, key
        assert any(s.startswith("https://") for s in p.sources), key
        assert any(ACCESSED in s for s in p.sources), key
        assert p.verify, key
        assert p.verify.split(":")[0].endswith("United Arab Emirates"), key

    r = await client.get(f"{PACKS_URL}/AE")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["home"], body["fiscal_year_start_month"]) == ("AE", True, 1)
    registrations = {i["code"]: i["name"] for i in body["registrations"]}
    assert registrations["CUSTOMS_CLIENT_CODE"] == "Customs client code (per emirate)"
    assert registrations["TRADE_LICENCE"] == "Trade licence (DED or free-zone authority)"
    assert body["calendar"][0]["weekend"] == ["sat", "sun"]
    assert [x["code"] for x in body["retention"]] == ["TAX_RECORDS", "CORPORATE_TAX_RECORDS"]
    assert [x["years"] for x in body["retention"]] == [5, 7]
    assert all(x["status"] == "to_verify" for x in body["retention"])
    assert body["document_languages"] == []  # none sourced (AE-RECORDS-LANGUAGE)
    assert body["residency"]["suggested_cells"] == ["me-1"]  # existing facts unchanged
    assert body["e_invoice"][0]["code"] == "UAE_E_INVOICE"
