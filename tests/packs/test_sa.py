"""Saudi Arabia pack (#92, ADR 0329): identity, VAT/CR/unified-number shapes, FASAH, calendar,
records language, retention and residency. Synthetic ids only."""

from __future__ import annotations

import random
import string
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
from app.core.constants import ActorType, Role, TradeDirection
from app.core.permissions import permissions_for
from app.core.setup_constants import TaxIdStatus
from app.core.tenancy import TenantContext
from app.packs.base import TRADE_RECORD_TYPES, ChecksumStatus
from app.packs.facts import (
    KNOWN_CELLS,
    RECORDS,
    FactStatus,
    HolidaySource,
    StartEvent,
    Weekday,
)
from app.packs.registry import PACKS, get_pack, has_deep_pack, list_packs, record_retention
from app.packs.sa import PACK
from app.packs.tax_id_check import assess_tax_id
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from tests.packs.pack_contents import problems

PACKS_URL = "/api/v1/country-packs"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
ACCESSED = "2026-12-03"


def _vat(rng: random.Random) -> str:
    return "3" + "".join(rng.choices(string.digits, k=13)) + "3"


# ---------------------------------------------------------------------------------------------
# AC1: the pack resolves, is registered, and the API serves and lists it


class _Enabled:
    async def codes(self) -> list[str]:
        return []


class _Tenants:
    def __init__(self, country: str) -> None:
        self._tenant = SimpleNamespace(country=country, timezone="Asia/Riyadh")

    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return self._tenant


@pytest.fixture
def sa_home(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants("SA"),  # type: ignore[arg-type]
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


async def test_ac1_sa_resolves_and_endpoint(client: httpx.AsyncClient, sa_home: None) -> None:
    for variant in ("SA", "sa", " SA "):
        assert get_pack(variant).code == "SA"
    assert get_pack("SA") is PACK
    assert PACKS["SA"] is PACK
    assert PACK in list_packs()
    assert has_deep_pack("SA")
    assert PACK.country == "SA"
    assert (PACK.name, PACK.default_currency, PACK.fiscal_year_start_month) == (
        "Saudi Arabia",
        "SAR",
        1,
    )
    assert PACK.tariff.name == "GCC Unified Customs Tariff (Saudi schedule)"
    for direction in TradeDirection:
        assert PACK.tariff.digits_for(direction) == (12,)
        assert PACK.validate_tariff_code("847130000012", direction).ok
        assert not PACK.validate_tariff_code("84713000", direction).ok

    r = await client.get(f"{PACKS_URL}/SA")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["name"], body["home"], body["enabled"]) == (
        "SA",
        "Saudi Arabia",
        True,
        True,
    )
    assert body["residency"]["suggested_cells"] == ["sa-1"]
    assert body["calendar"][0]["weekend"] == ["fri", "sat"]
    assert body["document_languages"][0]["languages"] == ["ar"]
    assert body["retention"][0]["code"] == "VAT_RECORDS"
    assert all(f["status"] == "to_verify" for f in body["retention"])

    listed = await client.get(PACKS_URL)
    assert listed.status_code == 200, listed.text
    items = {i["code"]: i for i in listed.json()["items"]}
    assert "SA" in items
    assert items["SA"]["home"] is True
    assert listed.json()["items"][0]["code"] == "SA"  # the home pack comes first


# ---------------------------------------------------------------------------------------------
# AC2: VAT registration number shape (ZATCA BR-KSA-40)


def test_ac2_vat_number_shape() -> None:
    vat = PACK.tax_id_type("VAT")
    assert vat is not None
    assert vat.name == "VAT registration number"
    assert vat.checksum is ChecksumStatus.NONE  # a published shape, no check digit
    assert vat.on_trade_documents
    rng = random.Random("SA-VAT")
    for _ in range(50):
        raw = _vat(rng)
        result = PACK.validate_tax_id("VAT", raw)
        assert result.ok, raw
        assert result.value == raw
    # The example of the ticket, with separators and Arabic-Indic digits normalised.
    assert PACK.validate_tax_id("vat", "300012345600003").value == "300012345600003"
    assert PACK.validate_tax_id("VAT", "300 0123 4560 0003").value == "300012345600003"
    assert PACK.validate_tax_id("VAT", "٣٠٠٠١٢٣٤٥٦٠٠٠٠٣").value == "300012345600003"
    for bad in (
        "310012345600002",  # must end with 3
        "200012345600003",  # must start with 3
        "30001234560003",  # 14 digits
        "3000123456000003",  # 16 digits
        "30001234560000A",
    ):
        result = PACK.validate_tax_id("VAT", bad)
        assert not result.ok, bad
        assert result.code is ValidationCode.TAX_ID_FORMAT
    assert PACK.validate_tax_id("VAT", " ").code is ValidationCode.REQUIRED
    assessed = assess_tax_id("SA", "VAT", "300012345600003")
    assert (assessed.status, assessed.type) == (TaxIdStatus.FORMAT_CHECKED, "VAT")
    assert assess_tax_id("SA", "VAT", "310012345600002").status is TaxIdStatus.INVALID


# ---------------------------------------------------------------------------------------------
# AC3: CR and unified-number shapes; FASAH registration


def test_ac3_cr_unified_fasah() -> None:
    crn = PACK.tax_id_type("CRN")
    unified = PACK.tax_id_type("UNIFIED_700")
    assert crn is not None
    assert unified is not None
    assert (crn.name, crn.hint, crn.checksum) == (
        "Commercial registration (CR)",
        "10 digits",
        ChecksumStatus.NONE,
    )
    assert (unified.name, unified.hint, unified.checksum) == (
        "Unified national number (700)",
        "10 digits starting with 7",
        ChecksumStatus.NONE,
    )
    # One seller id prints on trade documents (BR-KSA-08): the CR, not also the 700 number.
    assert crn.on_trade_documents
    assert not unified.on_trade_documents

    assert PACK.validate_tax_id("CRN", "1010123456").value == "1010123456"
    assert PACK.validate_tax_id("CRN", "7001234567").ok  # CRs issued since 2025 are 700 numbers
    for bad in ("101012345", "10101234567", "101012345A"):
        assert PACK.validate_tax_id("CRN", bad).code is ValidationCode.TAX_ID_FORMAT, bad

    assert PACK.validate_tax_id("UNIFIED_700", "700-123-4567").value == "7001234567"
    for bad in ("1001234567", "700123456", "70012345678"):
        assert PACK.validate_tax_id("UNIFIED_700", bad).code is ValidationCode.TAX_ID_FORMAT, bad

    codes = [r.code for r in PACK.registration_types()]
    assert codes == ["FASAH", "VAT", "CRN", "UNIFIED_700", "OTHER"]
    fasah = PACK.registration_type("fasah")
    assert fasah is not None
    assert fasah.name == "FASAH customs registration"
    assert fasah.validator is None  # no published shape: kept as entered
    assert PACK.validate_registration("FASAH", "  1010123456 ").value == "1010123456"
    assert PACK.validate_registration("FASAH", " ").code is ValidationCode.REQUIRED
    assert PACK.validate_registration("CRN", "1010123456").ok
    assert "FASAH" in PACK.customs_systems


# ---------------------------------------------------------------------------------------------
# AC4: calendar, records language, retention


def test_ac4_calendar_language_retention() -> None:
    (cal,) = PACK.calendar
    assert cal.weekend == (Weekday.FRI, Weekday.SAT)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "SA")
    assert PACK.calendar_on(date(2026, 12, 3)) is cal

    (lang,) = PACK.document_languages
    assert (lang.document, lang.languages) == (RECORDS, ("ar",))

    (vat_records,) = PACK.retention
    assert vat_records.code == "VAT_RECORDS"
    assert vat_records.years == 6
    # The end of the tax period has no StartEvent of its own: counted from the filing deadline of
    # that period's return, never earlier (ADR 0329); the source's own words stay in the notes.
    assert vat_records.start is StartEvent.FILING_DEADLINE
    assert "end of the tax period" in vat_records.notes[0]
    assert vat_records.legal_basis == "VAT Implementing Regulations art. 66(1)"
    assert {"CI", "FREIGHT_INV", "PAYMENT_ADVICE", "CUSTOMS_DEC"} <= set(vat_records.document_types)
    assert set(vat_records.document_types) == TRADE_RECORD_TYPES

    rule = record_retention("SA")
    assert rule is PACK.record_retention
    # Counted from issue, 6 years from the end of the tax period needs 6 + one period (<= 12
    # months): 7 years, never earlier than the law and not shorter than `_global`.
    assert rule.years == 7
    assert rule.years >= record_retention(None).years
    assert rule.document_types == frozenset(vat_records.document_types)
    assert "art. 66(1)" in rule.basis
    assert rule.retain_until("CI", date(2026, 3, 1)) == date(2033, 3, 1)
    # A record issued on the first day of a 12-month period is kept past the period end + 6 years.
    kept_until = rule.retain_until("CI", date(2026, 1, 1))
    assert kept_until is not None
    assert kept_until >= date(2032, 12, 31)
    assert rule.retain_until("QUOTATION", date(2026, 3, 1)) is None
    assert record_retention("SA") is not record_retention(None)

    residency = PACK.residency
    assert residency is not None
    assert residency.suggested_cells == ("sa-1",)
    assert "sa-1" in KNOWN_CELLS
    rules = {r.code: r for r in residency.rules}
    assert rules["VAT_RECORDS_IN_KINGDOM"].records_in_country
    assert not rules["PDPL_TRANSFERS"].records_in_country
    assert "art. 29" in rules["PDPL_TRANSFERS"].legal_basis


# ---------------------------------------------------------------------------------------------
# AC5: contents clean; every fact to verify, with a URL, an access date and the expert's check


def test_ac5_sa_contents_clean() -> None:
    assert problems(get_pack("SA")) == []
    facts = list(PACK.facts())
    assert len(facts) == 5
    for key, fact in PACK.keyed_facts():
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY, key
        assert any(s.startswith("https://") for s in p.sources), key
        assert any(ACCESSED in s for s in p.sources), key
        assert p.verify, key
        assert p.verify.split(":")[0].endswith("Saudi Arabia"), key
    assert [k for k, _ in PACK.keyed_facts()] == [
        "retention:VAT_RECORDS",
        "calendar",
        "residency:VAT_RECORDS_IN_KINGDOM",
        "residency:PDPL_TRANSFERS",
        "document_language:RECORDS",
    ]
    assert PACK.sources
    assert all(s.startswith("https://") for s in PACK.sources)
    assert PACK.no_rules == ()
