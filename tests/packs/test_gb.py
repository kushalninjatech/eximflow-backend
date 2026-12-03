"""United Kingdom pack (#27, ADR 0325): resolution, identifiers, facts and the API.

VAT numbers are synthetic, computed here from the modulus 97 rule (weights 8..2, 10, 1; the sum
divisible by 97, or leaving 42 for the 9755 series from 100 000 000) and cross-checked against
python-stdnum; they are not real companies' numbers."""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from stdnum.gb import vat as std_vat

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.setup_constants import TaxIdCheck, TaxIdStatus
from app.core.tenancy import TenantContext
from app.packs.base import ChecksumStatus, TaxIdHolder
from app.packs.facts import FactStatus, HolidaySource, Weekday
from app.packs.gb.pack import CRN_HINT, EORI_HINT, UTR_HINT, VAT_HINT, validate_gb_vat
from app.packs.registry import get_pack, has_deep_pack, list_packs
from app.packs.tax_id_check import assess_tax_id
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from app.validators.result import Severity
from tests.api.test_country_packs_endpoints import Enabled, Tenants, user
from tests.packs.pack_contents import problems

PACKS = "/api/v1/country-packs"
WEIGHTS = (8, 7, 6, 5, 4, 3, 2)


def classic(seven: str) -> str:
    """A 9-digit number whose check digits make the weighted sum divisible by 97."""
    total = sum(int(d) * w for d, w in zip(seven, WEIGHTS, strict=True))
    return f"{seven}{(-total) % 97:02d}"


def series_9755(seven: str) -> str:
    """A 9755-series number: check digits computed after adding 55 to the weighted sum."""
    total = sum(int(d) * w for d, w in zip(seven, WEIGHTS, strict=True))
    return f"{seven}{(-(total + 55)) % 97:02d}"


# --- AC1: GB and UK resolve to the pack; XI stays in the EU pack


def test_ac1_gb_and_uk_resolve_xi_stays_eu() -> None:
    for code in ("GB", "gb", "UK", "uk", " Uk "):
        pack = get_pack(code)
        assert (pack.code, pack.name, pack.country) == ("GB", "United Kingdom", "GB")
    assert has_deep_pack("UK")
    assert "GB" in {p.code for p in list_packs()}
    xi = get_pack("XI")
    assert (xi.code, xi.member_state) == ("EU", "XI")
    assert xi.validate_tax_id("VAT", "XI" + classic("1234567")).ok
    gb = get_pack("GB")
    assert (gb.default_currency, gb.fiscal_year_start_month) == ("GBP", 4)
    assert gb.tariff.name == "UK Global Tariff"
    assert (gb.tariff.import_digits, gb.tariff.export_digits) == ((10,), (8,))


# --- AC2: VAT registration numbers


def test_synthetic_numbers_follow_the_rule() -> None:
    """The hand-computed numbers below come from the helpers above."""
    assert classic("1234567") == "123456782"
    assert series_9755("1234567") == "123456727"
    assert classic("0123456") == "012345620"
    assert series_9755("0123456") == "012345662"


@pytest.mark.parametrize(
    ("raw", "normalised"),
    [
        (" gb 123 4567 82 ", "GB123456782"),  # classic modulus 97
        ("GB123456727", "GB123456727"),  # 9755 series
        ("012345620", "GB012345620"),  # below 100 000 000, no GB prefix
        ("GB 123 4567 82 001", "GB123456782001"),  # branch trader: 9 + 3 digits
        ("gbgd123", "GBGD123"),  # government department, no check digits
    ],
)
def test_ac2_vat_check_valid_and_invalid(raw: str, normalised: str) -> None:
    r = get_pack("GB").validate_tax_id("VAT", raw)
    assert (r.ok, r.value, r.issues) == (True, normalised, ())
    assert std_vat.is_valid(normalised)


@pytest.mark.parametrize(
    "raw",
    [
        " gb 123 4567 89 ",  # the ticket's example: remainder 7
        "GB123456783",  # one off the classic check digits
        "GB012345662",  # 9755 check digits on a number below 100 000 000
        "GB987654321",
    ],
)
def test_ac2_failed_check_names_the_vat_number(raw: str) -> None:
    """HMRC names the modulus 97 check but doesn't publish it (UNOFFICIAL): a failed check is
    flagged on the VAT registration number and never silently accepted."""
    r = validate_gb_vat(raw)
    assert not std_vat.is_valid(r.value or raw)
    (issue,) = r.issues
    assert issue.code is ValidationCode.TAX_ID_CHECKSUM
    assert issue.severity is Severity.WARNING
    assert issue.params["name"] == "VAT registration number"
    assert "VAT registration number" in issue.message
    assert r.value == "GB" + re.sub(r"\D", "", raw)
    a = assess_tax_id("GB", "VAT", raw)
    assert (a.status, a.check, a.issue) == (
        TaxIdStatus.FORMAT_CHECKED,
        TaxIdCheck.UNOFFICIAL_CHECK_DIGIT,
        issue,
    )


@pytest.mark.parametrize(
    "raw", ["GB12345678", "GB1234567820", "GBHA500", "GBGD12", "XI123456782", "DE123456782"]
)
def test_vat_shape_errors_carry_the_hint(raw: str) -> None:
    r = validate_gb_vat(raw)
    assert not r.ok
    assert r.code is ValidationCode.TAX_ID_FORMAT
    assert VAT_HINT in (r.message or "")


def test_vat_agrees_with_stdnum_on_random_numbers() -> None:
    rng = random.Random(27)
    for _ in range(2000):
        nine = f"{rng.randrange(10**9):09d}"
        r = validate_gb_vat(nine)
        assert r.ok
        assert (not r.issues) == std_vat.is_valid(nine), nine


def test_vat_type_flags() -> None:
    vat = get_pack("GB").tax_id_type("vat")
    assert vat is not None
    assert (vat.name, vat.holder, vat.checksum, vat.on_trade_documents) == (
        "VAT registration number",
        TaxIdHolder.BUSINESS,
        ChecksumStatus.UNOFFICIAL,
        True,
    )


# --- AC3: EORI, CRN and UTR shapes


GOOD_SHAPES = [
    ("EORI", " gb 1234 5678 9000 ", "GB123456789000"),
    ("CRN", "01234567", "01234567"),
    ("CRN", "sc 123456", "SC123456"),
    ("CRN", "NI012345", "NI012345"),
    ("CRN", "OC301234", "OC301234"),
    ("CRN", "R0001234", "R0001234"),
    ("UTR", "12345 67890", "1234567890"),
    ("UTR", "k1234567890", "1234567890"),
    ("UTR", "1234567890K", "1234567890"),
]
BAD_SHAPES = [
    ("EORI", "GB12345678900", EORI_HINT),  # 11 digits
    ("EORI", "GB1234567890001", EORI_HINT),  # 13 digits
    ("EORI", "XI123456789000", EORI_HINT),  # Northern Ireland: the EU pack's
    ("EORI", "123456789000", EORI_HINT),  # no country code
    ("CRN", "1234567", CRN_HINT),  # 7 digits
    ("CRN", "SC1234567", CRN_HINT),
    ("CRN", "S1234567", CRN_HINT),  # one-letter prefix
    ("CRN", "123456AB", CRN_HINT),
    ("UTR", "123456789", UTR_HINT),
    ("UTR", "1234567890123", UTR_HINT),  # 13 digits: to verify (GB-UTR-13-DIGITS)
    ("UTR", "12345A7890", UTR_HINT),
]


@pytest.mark.parametrize(("code", "raw", "normalised"), GOOD_SHAPES)
def test_ac3_eori_crn_utr_shapes(code: str, raw: str, normalised: str) -> None:
    r = get_pack("GB").validate_registration(code, raw)
    assert (r.ok, r.value, r.issues) == (True, normalised, ())


@pytest.mark.parametrize(("code", "raw", "hint"), BAD_SHAPES)
def test_ac3_malformed_values_fail_with_the_hint(code: str, raw: str, hint: str) -> None:
    r = get_pack("GB").validate_registration(code, raw)
    assert not r.ok
    assert r.code is ValidationCode.TAX_ID_FORMAT
    assert r.errors[0].params["hint"] == hint
    assert hint in (r.message or "")


@pytest.mark.parametrize("code", ["EORI", "CRN", "UTR", "VAT"])
def test_ac3_empty_is_required(code: str) -> None:
    assert get_pack("GB").validate_registration(code, "  ").code is ValidationCode.REQUIRED


def test_vat_prefix_alone_is_required() -> None:
    assert validate_gb_vat(" gb ").code is ValidationCode.REQUIRED


def test_registrations_and_tax_ids() -> None:
    pack = get_pack("GB")
    assert [t.code for t in pack.tax_ids] == ["VAT", "CRN", "UTR"]
    assert [r.code for r in pack.registrations] == ["EORI"]
    eori = pack.registration_type("EORI")
    assert eori is not None
    assert (eori.on_trade_documents, eori.expires) == (True, False)
    on_docs = {r.code for r in pack.registration_types() if r.on_trade_documents}
    assert on_docs == {"EORI", "VAT", "CRN"}
    utr = pack.tax_id_type("UTR")
    assert utr is not None
    assert (utr.holder, utr.on_trade_documents) == (TaxIdHolder.ANY, False)
    # Another jurisdiction's types are refused, not guessed.
    assert pack.validate_tax_id("GSTIN", "x").code is ValidationCode.TAX_ID_TYPE_UNKNOWN


# --- AC4: facts are complete, to verify, sourced with access dates


def test_ac4_gb_facts_are_to_verify_with_sources() -> None:
    pack = get_pack("GB")
    assert problems(pack) == []
    keyed = dict(pack.keyed_facts())
    assert set(keyed) == {
        "calendar",
        "residency:UK_GDPR_TRANSFERS",
        "residency:EU_ADEQUACY_FOR_UK",
        "numbering:CI",
        "document_language:CI",
    }
    for key, fact in keyed.items():
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY, key
        assert p.verify, key
        assert p.verify.strip(), key
        assert any(s.startswith("https://") for s in p.sources), key
        assert all(re.search(r" \(read 2026-12-\d\d\)$", s) for s in p.sources), key
    calendar = pack.calendar[0]
    assert (calendar.weekend, calendar.holiday_source) == (
        (Weekday.SAT, Weekday.SUN),
        HolidaySource.PYTHON_HOLIDAYS,
    )
    assert (calendar.holiday_country, calendar.holiday_subdivision) == ("GB", "GB-ENG")
    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("eu-1",)
    assert not any(r.records_in_country for r in pack.residency.rules)
    numbering = pack.numbering[0]
    assert numbering.allows("INV-2026-0001")
    assert not numbering.allows(" INV-1")
    assert not numbering.allows("")
    language = pack.document_languages[0]
    assert (language.document, language.languages, language.translations_allowed) == (
        "CI",
        ("en",),
        True,
    )


def test_pack_sources_are_primary_urls() -> None:
    pack = get_pack("GB")
    assert pack.sources
    assert all(s.startswith("https://") for s in pack.sources)
    # Government sources only (gov.uk and HMRC / Companies House services under it).
    assert all(s.split("/")[2].endswith("gov.uk") for s in pack.sources)


# --- AC5: the API


NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@pytest.fixture
def api(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        Enabled(["GB"]),  # type: ignore[arg-type]
        Tenants("GB"),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    with clock.frozen_at(NOW):
        yield


@pytest.mark.usefixtures("api")
async def test_ac5_country_pack_gb_endpoint(client: httpx.AsyncClient) -> None:
    for code in ("GB", "uk"):
        r = await client.get(f"{PACKS}/{code}")
        assert r.status_code == 200, r.text
        pack = r.json()
        assert (pack["code"], pack["name"], pack["home"]) == ("GB", "United Kingdom", True)
    assert [t["code"] for t in pack["tax_ids"]] == ["VAT", "CRN", "UTR"]
    assert {"EORI", "VAT", "CRN", "UTR"} <= {r["code"] for r in pack["registrations"]}
    assert pack["fiscal_year_start_month"] == 4
    (calendar,) = pack["calendar"]
    assert (calendar["status"], calendar["holiday_country"], calendar["weekend"]) == (
        "to_verify",
        "GB",
        ["sat", "sun"],
    )
    assert calendar["holiday_subdivision"] == "GB-ENG"
    assert calendar["verify"]
    assert pack["residency"]["suggested_cells"] == ["eu-1"]
    assert {r["code"] for r in pack["residency"]["rules"]} == {
        "UK_GDPR_TRANSFERS",
        "EU_ADEQUACY_FOR_UK",
    }
    assert [(n["document"], n["status"]) for n in pack["numbering"]] == [("CI", "to_verify")]
    assert [(d["document"], d["languages"]) for d in pack["document_languages"]] == [("CI", ["en"])]
    assert pack["tax_treatments"] == []
    listing = await client.get(PACKS)
    assert listing.status_code == 200
    body = listing.json()
    assert body["home"] == "GB"
    assert "GB" in {p["code"] for p in body["items"]}


@pytest.mark.usefixtures("api")
async def test_xi_endpoint_stays_eu(client: httpx.AsyncClient) -> None:
    r = await client.get(f"{PACKS}/XI")
    assert r.status_code == 200, r.text
    assert r.json()["code"] == "EU"
