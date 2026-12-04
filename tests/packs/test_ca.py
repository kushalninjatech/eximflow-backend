"""Canada pack identity (#129): the RM, RT and CARM registrations, the calendar, the fiscal year and
the document-language position.

Business Numbers here are synthetic: 123456782 is 12345678 with its Luhn check digit (computed
in `test_synthetic_bns_follow_luhn`), not a real company's number."""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_company_service, get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.packs.ca.facts import CALENDAR, DOCUMENT_LANGUAGES
from app.packs.facts import FactStatus, HolidaySource, PackCalendar, Weekday
from app.packs.registry import get_pack
from app.services.calendars.business_days import holidays_supported
from app.services.company_service import CompanyService
from app.services.country_pack_service import CountryPackService
from app.validators.checksums import luhn_valid
from app.validators.codes import ValidationCode
from tests.api.test_country_packs_endpoints import Enabled, Tenants, user
from tests.packs import synth
from tests.packs.pack_contents import problems

BN = "123456782"  # Luhn-valid
BAD_CHECK_BN = "123456789"  # right shape, Luhn check digit wrong
CA = get_pack("CA")
# Written out, not imported, so a changed hint fails here.
RM_HINT = "9-digit BN + RM + 4 digits, e.g. 123456789RM0001"
RT_HINT = "9-digit BN + RT + 4 digits, e.g. 123456789RT0001"
CARM_HINT = "the RM account linked in the CARM Client Portal, e.g. 123456789RM0001"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


def test_synthetic_bns_follow_luhn() -> None:
    assert luhn_valid(BN)
    assert not luhn_valid(BAD_CHECK_BN)
    rng = random.Random(129)
    for _ in range(50):
        bn = synth.bn9(rng)
        result = CA.validate_registration("RM", f"{bn}RM0001")
        assert result.ok
        assert result.warnings == ()
        assert result.value == f"{bn}RM0001"


# --- AC1: RM import-export program account


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        (f"{BN} RM 0001", f"{BN}RM0001"),
        (f"{BN}RM0001", f"{BN}RM0001"),
        (f"  {BN.lower()}rm0042 ", f"{BN}RM0042"),
        (f"{BN}-RM-9999", f"{BN}RM9999"),
    ],
)
def test_ac1_rm_program_account(raw: str, value: str) -> None:
    result = CA.validate_registration("rm", raw)
    assert result.ok, result.message
    assert result.value == value
    assert result.warnings == ()


@pytest.mark.parametrize(
    "raw",
    [
        f"{BN}RT0001",  # the GST/HST program identifier in the RM field
        f"{BN}RC0001",
        BN,  # the BN alone is not a program account
        f"{BN}RM001",  # reference number too short
        f"{BN}RM00001",
        "12345678RM0001",  # BN of 8 digits
        "1234567820RM0001",  # BN of 10 digits
        "12345678ARM0001",  # BN with a letter
    ],
)
def test_ac1_wrong_program_or_invalid_bn_fails(raw: str) -> None:
    result = CA.validate_registration("RM", raw)
    assert not result.ok
    assert result.code is ValidationCode.TAX_ID_FORMAT
    assert result.errors[0].params["hint"] == RM_HINT


def test_ac1_bn_check_digit_is_checked_like_the_bn() -> None:
    """The CRA publishes no check-digit algorithm, so a mismatch on the BN part is the BN's own
    warning, never a silent pass."""
    result = CA.validate_registration("RM", f"{BAD_CHECK_BN}RM0001")
    bn = CA.validate_tax_id("BN", BAD_CHECK_BN)
    assert result.ok
    assert bn.ok
    assert [w.code for w in result.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    assert [w.code for w in result.warnings] == [w.code for w in bn.warnings]


def test_ac1_empty_rm_is_required() -> None:
    assert CA.validate_registration("RM", "   ").code is ValidationCode.REQUIRED


def test_ac1_rm_type_prints_on_trade_documents() -> None:
    rm = CA.registration_type("RM")
    assert rm is not None
    assert (rm.name, rm.hint, rm.on_trade_documents) == (
        "Import-export program account (RM)",
        RM_HINT,
        True,
    )
    # The 4-digit reference number tells accounts of the same type apart (RM0001, RM0002).
    assert (rm.expires, rm.multiple) == (False, True)


def test_bn_tax_id_is_unchanged() -> None:
    assert [t.code for t in CA.tax_ids] == ["BN"]
    assert CA.validate_tax_id("BN", BN).value == BN
    assert CA.validate_tax_id("BN", f"{BN}RT0001").value == f"{BN}RT0001"


# --- AC2: RT and CARM registrations, listed by the pack and the API


def test_ac2_rt_and_carm_registrations() -> None:
    assert [t.code for t in CA.registration_types()] == ["RM", "RT", "CARM", "BN", "OTHER"]
    rt, carm = CA.registration_type("RT"), CA.registration_type("CARM")
    assert rt is not None
    assert carm is not None
    assert (rt.name, rt.hint) == ("GST/HST program account (RT)", RT_HINT)
    assert (carm.name, carm.hint) == ("CARM client portal registration", CARM_HINT)
    assert (rt.multiple, carm.multiple) == (True, False)
    assert all(t.hint.strip() for t in CA.registration_types())
    assert not rt.on_trade_documents
    assert not carm.on_trade_documents

    ok = CA.validate_registration("RT", f"{BN} RT 0001")
    assert (ok.ok, ok.value) == (True, f"{BN}RT0001")
    wrong = CA.validate_registration("RT", f"{BN}RM0001")
    assert wrong.code is ValidationCode.TAX_ID_FORMAT
    assert wrong.errors[0].params["hint"] == RT_HINT
    assert CA.validate_registration("RT", "1234RT0001").code is ValidationCode.TAX_ID_FORMAT
    checksum = CA.validate_registration("RT", f"{BAD_CHECK_BN}RT0001")
    assert checksum.ok
    assert [w.code for w in checksum.warnings] == [ValidationCode.TAX_ID_CHECKSUM]

    linked = CA.validate_registration("carm", f"{BN} rm 0001")
    assert (linked.ok, linked.value) == (True, f"{BN}RM0001")
    carm_wrong = CA.validate_registration("CARM", f"{BN}RT0001")
    assert carm_wrong.code is ValidationCode.TAX_ID_FORMAT
    assert carm_wrong.errors[0].params == {
        "name": "CARM client portal registration",
        "hint": CARM_HINT,
    }
    assert CA.validate_registration("CARM", "").code is ValidationCode.REQUIRED


def test_ac2_other_packs_do_not_get_canadian_registrations() -> None:
    for code in ("US", "MX", "IN", "GB"):
        assert not {"RM", "RT", "CARM"} & {t.code for t in get_pack(code).registration_types()}
    result = get_pack("US").validate_registration("RM", f"{BN}RM0001")
    assert result.code is ValidationCode.REGISTRATION_TYPE_UNKNOWN


@pytest.fixture
def api(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    company = CompanyService(
        ctx,
        tenants=Tenants("CA"),  # type: ignore[arg-type]
        # Listing registration types reads only the pack: no repository is touched.
        registrations=None,  # type: ignore[arg-type]
        timers=None,  # type: ignore[arg-type]
        audit=None,  # type: ignore[arg-type]
        events=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
        scanner=None,  # type: ignore[arg-type]
    )
    packs = CountryPackService(
        ctx,
        Enabled(["CA"]),  # type: ignore[arg-type]
        Tenants("CA"),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_company_service] = lambda: company
    app.dependency_overrides[get_country_pack_service] = lambda: packs
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    with clock.frozen_at(NOW):
        yield


@pytest.mark.usefixtures("api")
async def test_ac2_registration_types_route_lists_them(client: httpx.AsyncClient) -> None:
    for query in ("?country=CA", ""):  # explicit, then the workspace's country (CA)
        r = await client.get(f"/api/v1/registration-types{query}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["country"], body["pack"]) == ("CA", "CA")
        types = {t["code"]: t for t in body["types"]}
        assert list(types) == ["RM", "RT", "CARM", "BN", "OTHER"]
        assert types["RM"] == {
            "code": "RM",
            "name": "Import-export program account (RM)",
            "hint": RM_HINT,
            "expires": False,
            "multiple": True,
            "on_trade_documents": True,
        }
        assert (types["RT"]["hint"], types["RT"]["multiple"]) == (RT_HINT, True)
        assert (types["CARM"]["hint"], types["CARM"]["multiple"]) == (CARM_HINT, False)


@pytest.mark.usefixtures("api")
async def test_ac2_country_pack_endpoint_shows_registrations_and_calendar(
    client: httpx.AsyncClient,
) -> None:
    r = await client.get("/api/v1/country-packs/CA")
    assert r.status_code == 200, r.text
    pack = r.json()
    assert {"RM", "RT", "CARM", "BN"} <= {reg["code"] for reg in pack["registrations"]}
    (calendar,) = pack["calendar"]
    assert (calendar["status"], calendar["holiday_country"], calendar["weekend"]) == (
        "to_verify",
        "CA",
        ["sat", "sun"],
    )
    assert calendar["holiday_subdivision"] is None
    assert calendar["verify"]
    assert pack["document_languages"] == []
    assert pack["fiscal_year_start_month"] == 1


# --- AC3: calendar (to_verify), fiscal year, document languages, contents check


def test_ac3_ca_calendar_and_contents() -> None:
    assert CA.calendar == CALENDAR
    (calendar,) = CA.calendar
    assert isinstance(calendar, PackCalendar)
    assert calendar.weekend == (Weekday.SAT, Weekday.SUN)
    assert calendar.holiday_source is HolidaySource.PYTHON_HOLIDAYS
    assert (calendar.holiday_country, calendar.holiday_subdivision) == ("CA", None)
    assert any("province" in note for note in calendar.notes)
    assert calendar.status is FactStatus.TO_VERIFY
    assert calendar.provenance.verify is not None
    assert "Customs broker (Canada)" in calendar.provenance.verify
    (source,) = calendar.provenance.sources
    assert source.startswith("https://www.canada.ca/")
    assert "read 2026-12-04" in source
    assert CA.calendar_on(date(2027, 7, 1)) is calendar
    assert holidays_supported("CA", None)
    assert problems(CA) == []


def test_ac3_fiscal_year_and_document_languages() -> None:
    assert CA.fiscal_year_start_month == 1
    # No primary source binds the language of B2B trade documents: the pack states nothing.
    assert DOCUMENT_LANGUAGES == ()
    assert CA.document_languages == ()


def test_ac3_calendar_is_keyed_for_the_verify_register() -> None:
    keys = {key for key, fact in CA.keyed_facts() if fact.status is FactStatus.TO_VERIFY}
    assert "calendar" in keys
