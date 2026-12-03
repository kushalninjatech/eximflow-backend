"""Switzerland pack (#68, ADR 0327): resolution, UID and VAT numbers, the Passar business partner
registration, facts and the API.

UIDs are synthetic: eight digits completed with a check digit computed here from the rule the
BFS names ("Modulo 11") with the eCH-0097 weights 5, 4, 3, 2, 7, 6, 5, 4, and cross-checked
against python-stdnum. The fixed examples are the BFS's own dummy (CHE-999.999.996), the
eCH-0097 worked example (CHE-109.322.551) and the ticket's example (CHE-116.281.710)."""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from stdnum.ch import uid as std_uid
from stdnum.ch import vat as std_vat

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.setup_constants import TaxIdCheck, TaxIdStatus
from app.core.tenancy import TenantContext
from app.packs.base import ChecksumStatus, TaxIdHolder
from app.packs.ch.pack import (
    PASSAR_BP_HINT,
    PASSAR_BP_NAME,
    UID_HINT,
    UID_NAME,
    VAT_HINT,
    VAT_NAME,
    uid_check_digit,
    validate_uid,
    validate_vat,
)
from app.packs.facts import FactStatus, HolidaySource, Weekday
from app.packs.registry import EU_MEMBER_STATES, get_pack, has_deep_pack, list_packs
from app.packs.tax_id_check import assess_tax_id
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from app.validators.result import Severity
from tests.api.test_country_packs_endpoints import Enabled, Tenants, user
from tests.packs.pack_contents import problems

PACKS = "/api/v1/country-packs"
WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4)


def check(eight: str) -> int:
    """11 minus the weighted sum modulo 11 (0 for a remainder of 0); 10 means "never issued"."""
    remainder = sum(int(d) * w for d, w in zip(eight, WEIGHTS, strict=True)) % 11
    return 0 if remainder == 0 else 11 - remainder


def uid(eight: str) -> str:
    digit = check(eight)
    assert digit != 10, eight
    return f"CHE{eight}{digit}"


def display(number: str) -> str:
    d = number[3:]
    return f"CHE-{d[:3]}.{d[3:6]}.{d[6:]}"


def bodies(predicate: Callable[[int], bool], n: int, seed: str) -> list[str]:
    """`n` synthetic 8-digit bodies whose check result satisfies `predicate`."""
    rng = random.Random(seed)
    found: list[str] = []
    while len(found) < n:
        body = f"{rng.randrange(10**8):08d}"
        if predicate(check(body)):
            found.append(body)
    return found


VALID_BODIES = bodies(lambda c: c != 10, 4, "ch-valid")
TEN_BODIES = bodies(lambda c: c == 10, 3, "ch-ten")


# --- AC1: CH resolves to its own pack (never the EU's), and the API serves it


NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@pytest.fixture
def api(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        Enabled(["CH"]),  # type: ignore[arg-type]
        Tenants("CH"),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    with clock.frozen_at(NOW):
        yield


@pytest.mark.usefixtures("api")
async def test_ac1_ch_resolves_and_endpoint(client: httpx.AsyncClient) -> None:
    for code in ("CH", "ch", " Ch "):
        pack = get_pack(code)
        assert (pack.code, pack.name, pack.country, pack.member_state) == (
            "CH",
            "Switzerland",
            "CH",
            None,
        )
    assert has_deep_pack("CH")
    assert "CH" not in EU_MEMBER_STATES
    assert "CH" in {p.code for p in list_packs()}

    r = await client.get(f"{PACKS}/CH")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["name"], body["home"]) == ("CH", "Switzerland", True)
    assert body["default_currency"] == "CHF"
    assert body["fiscal_year_start_month"] == 1
    assert [t["code"] for t in body["tax_ids"]] == ["UID", "VAT"]
    assert {"PASSAR_BP", "UID", "VAT"} <= {x["code"] for x in body["registrations"]}
    (calendar,) = body["calendar"]
    assert (calendar["status"], calendar["holiday_country"], calendar["weekend"]) == (
        "to_verify",
        "CH",
        ["sat", "sun"],
    )
    assert calendar["holiday_subdivision"] is None
    assert body["residency"]["suggested_cells"] == ["eu-1"]

    listing = await client.get(PACKS)
    assert listing.status_code == 200, listing.text
    assert listing.json()["home"] == "CH"
    assert "CH" in {p["code"] for p in listing.json()["items"]}


def test_ch_identity() -> None:
    pack = get_pack("CH")
    assert (pack.default_currency, pack.fiscal_year_start_month) == ("CHF", 1)
    assert pack.tariff.name == "Swiss customs tariff (Tares)"
    assert (pack.tariff.import_digits, pack.tariff.export_digits) == ((8,), (8,))


def test_liechtenstein_stays_global() -> None:
    """LI is in the Swiss customs territory; its VAT numbers are unconfirmed (ADR 0327): not CH."""
    assert get_pack("LI").code == "_global"
    assert get_pack("LI").validate_tax_id("UID", uid(VALID_BODIES[0])).code is (
        ValidationCode.TAX_ID_TYPE_UNKNOWN
    )


# --- AC2: UID, modulus 11


def test_synthetic_numbers_follow_the_rule() -> None:
    """The published examples and the helper agree with the implementation and python-stdnum."""
    assert uid("99999999") == "CHE999999996"  # BFS, UIDV commentary on Art. 5
    assert uid("10932255") == "CHE109322551"  # eCH-0097 §2.4.2 worked example
    assert uid("11628171") == "CHE116281710"  # the ticket's example: remainder 0 -> 0
    for body in [*VALID_BODIES, "99999999", "10932255", "11628171"]:
        assert uid_check_digit(body) == check(body)
        assert std_uid.is_valid(uid(body))
    for body in TEN_BODIES:
        assert uid_check_digit(body) is None


VALID_UIDS = [
    *(display(uid(b)) for b in VALID_BODIES),  # CHE-123.456.789
    uid(VALID_BODIES[0]),  # CHE123456789
    " che " + " ".join(re.findall(r"\d{3}", uid(VALID_BODIES[1])[3:])) + " ",  # spaces, case
    "CHE-999.999.996",
    "CHE-109.322.551",
    "CHE-116.281.710",
]


@pytest.mark.parametrize("raw", VALID_UIDS)
def test_ac2_uid_mod11(raw: str) -> None:
    r = get_pack("CH").validate_tax_id("UID", raw)
    assert (r.ok, r.issues) == (True, ())
    assert r.value is not None
    assert re.fullmatch(r"CHE\d{9}", r.value)
    assert r.value == "CHE" + re.sub(r"\D", "", raw)
    assert std_uid.is_valid(r.value)
    a = assess_tax_id("CH", "UID", raw)
    assert (a.status, a.issue, a.value) == (TaxIdStatus.FORMAT_CHECKED, None, r.value)


def _wrong_digit(number: str) -> str:
    return number[:-1] + str((int(number[-1]) + 1) % 10)


WRONG_CHECK = [
    *(_wrong_digit(display(uid(b))) for b in VALID_BODIES),
    "CHE-999.999.997",
    "CHE-116.281.711",
    # A check result of 10 is never issued: every ninth digit fails.
    *(display(f"CHE{b}{d}") for b in TEN_BODIES for d in (0, 1, 9)),
]


@pytest.mark.parametrize("raw", WRONG_CHECK)
def test_ac2_uid_mod11_wrong_check_digit_fails(raw: str) -> None:
    """The BFS names "Modulo 11" but not its weights (UNOFFICIAL): a failed check is flagged on
    the UID and never silently accepted; it warns rather than blocks."""
    r = validate_uid(raw)
    assert not std_uid.is_valid(raw)
    (issue,) = r.issues
    assert issue.code is ValidationCode.TAX_ID_CHECKSUM
    assert issue.severity is Severity.WARNING
    assert issue.params["name"] == UID_NAME
    a = assess_tax_id("CH", "UID", raw)
    assert (a.status, a.check) == (TaxIdStatus.FORMAT_CHECKED, TaxIdCheck.UNOFFICIAL_CHECK_DIGIT)
    assert a.issue is not None
    assert a.issue.code is ValidationCode.TAX_ID_CHECKSUM


@pytest.mark.parametrize(
    "raw",
    [
        "999.999.996",  # no CHE prefix
        "CH999999996",  # two-letter prefix
        "CHE-999.999.99",  # 8 digits
        "CHE-999.999.9960",  # 10 digits
        "CHE-999.999.99A",
        "ADM-999.999.996",  # administrative numbers are not UIDs
        "CHE-999.999.996 MWST",  # a VAT number is a different type
    ],
)
def test_uid_shape_errors_carry_the_hint(raw: str) -> None:
    r = validate_uid(raw)
    assert not r.ok
    assert r.code is ValidationCode.TAX_ID_FORMAT
    assert r.errors[0].params["hint"] == UID_HINT


def test_uid_empty_is_required() -> None:
    assert validate_uid("  ").code is ValidationCode.REQUIRED


def test_uid_agrees_with_stdnum_on_random_numbers() -> None:
    rng = random.Random(68)
    for _ in range(3000):
        number = f"CHE{rng.randrange(10**9):09d}"
        r = validate_uid(number)
        assert r.ok
        assert (not r.issues) == std_uid.is_valid(number), number


# --- AC3: VAT number = UID + MWST, TVA or IVA


@pytest.mark.parametrize(
    ("raw", "normalised"),
    [
        ("CHE-116.281.710 MWST", "CHE116281710MWST"),  # the ticket's example
        ("CHE-116.281.710MWST", "CHE116281710MWST"),
        ("CHE116281710MWST", "CHE116281710MWST"),
        ("CHE-999.999.996 TVA", "CHE999999996TVA"),
        ("che 999 999 996 iva", "CHE999999996IVA"),
        ("CHE-109.322.551 IVA", "CHE109322551IVA"),
        # Also in the commercial register: HR/MWST, RC/TVA, RC/IVA (UIDV Art. 8 commentary).
        ("CHE-999.999.996 HR/MWST", "CHE999999996MWST"),
        ("CHE-999.999.996 RC/TVA", "CHE999999996TVA"),
        ("CHE-999.999.996 RC/IVA", "CHE999999996IVA"),
    ],
)
def test_ac3_vat_suffixes(raw: str, normalised: str) -> None:
    r = get_pack("CH").validate_tax_id("VAT", raw)
    assert (r.ok, r.value, r.issues) == (True, normalised, ())
    assert std_vat.is_valid(normalised)
    a = assess_tax_id("CH", "VAT", raw)
    assert (a.status, a.value, a.issue) == (TaxIdStatus.FORMAT_CHECKED, normalised, None)


@pytest.mark.parametrize(
    "raw",
    [
        "CHE-999.999.996 VAT",  # ESTV: the English abbreviation is not allowed
        "CHE-999.999.996 TPV",
        "CHE-999.999.996 HR",  # commercial register only, not a VAT number
        "CHE-999.999.996 MWS",
        "CHE-999.999.996 MWSTT",
        "CHE-999.999.996",  # a UID without the VAT suffix
        "CHE-999.999.996 HR/TVA",  # suffixes in different languages
        "CHE-999.999.996 MWST/HR",
        "MWST CHE-999.999.996",
        "999.999.996 MWST",
        "CHE-999.999.99 MWST",
    ],
)
def test_ac3_vat_other_suffixes_fail(raw: str) -> None:
    r = validate_vat(raw)
    assert not r.ok
    assert r.code is ValidationCode.TAX_ID_FORMAT
    assert r.errors[0].params["hint"] == VAT_HINT
    assert assess_tax_id("CH", "VAT", raw).status is TaxIdStatus.INVALID


def test_ac3_vat_runs_the_uid_check_on_its_digits() -> None:
    for raw in ("CHE-999.999.997 MWST", display(f"CHE{TEN_BODIES[0]}0") + " TVA"):
        r = validate_vat(raw)
        (issue,) = r.issues
        assert (issue.code, issue.severity) == (ValidationCode.TAX_ID_CHECKSUM, Severity.WARNING)
        assert issue.params["name"] == VAT_NAME
        assert not std_vat.is_valid(raw)


def test_tax_id_types() -> None:
    pack = get_pack("CH")
    assert [(t.code, t.name) for t in pack.tax_ids] == [("UID", UID_NAME), ("VAT", VAT_NAME)]
    for t in pack.tax_ids:
        assert (t.holder, t.checksum, t.on_trade_documents) == (
            TaxIdHolder.BUSINESS,
            ChecksumStatus.UNOFFICIAL,
            True,
        )
    # Another jurisdiction's types are refused, not guessed.
    assert pack.validate_tax_id("EORI", "x").code is ValidationCode.TAX_ID_TYPE_UNKNOWN


# --- AC4: the Passar business partner registration; facts complete, to verify, sourced


def test_ac4_passar_bp_and_contents_clean() -> None:
    pack = get_pack("CH")
    assert [r.code for r in pack.registrations] == ["PASSAR_BP"]
    bp = pack.registration_type("passar_bp")
    assert bp is not None
    assert (bp.name, bp.hint, bp.on_trade_documents, bp.expires, bp.multiple) == (
        PASSAR_BP_NAME,
        PASSAR_BP_HINT,
        False,
        False,
        False,
    )
    # BAZG publishes no format for the BP ID: free text, trimmed (VERIFY CH-PASSAR-BP-ID-FORMAT).
    assert pack.validate_registration("PASSAR_BP", "  GP 1234  5678 ").value == "GP 1234 5678"
    assert pack.validate_registration("PASSAR_BP", " ").code is ValidationCode.REQUIRED
    assert pack.validate_registration("PASSAR_BP", "1" * 65).code is ValidationCode.TAX_ID_FORMAT
    assert [r.code for r in pack.registration_types()] == ["PASSAR_BP", "UID", "VAT", "OTHER"]

    assert problems(pack) == []
    keyed = dict(pack.keyed_facts())
    assert set(keyed) == {"calendar", "residency:FADP_TRANSFERS", "residency:EU_ADEQUACY_FOR_CH"}
    for key, fact in keyed.items():
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY, key
        assert p.verify, key
        assert p.verify.strip(), key
        assert all(s.startswith("https://") for s in p.sources), key
        assert all(re.search(r" \(read 2026-12-03\)$", s) for s in p.sources), key
    calendar = pack.calendar[0]
    assert (calendar.weekend, calendar.holiday_source) == (
        (Weekday.SAT, Weekday.SUN),
        HolidaySource.PYTHON_HOLIDAYS,
    )
    assert (calendar.holiday_country, calendar.holiday_subdivision) == ("CH", None)
    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("eu-1",)
    assert not any(r.records_in_country for r in pack.residency.rules)
    # Numbering and document languages: no source states them, so the pack states nothing.
    assert (pack.numbering, pack.document_languages) == ((), ())


def test_pack_sources_are_primary_urls() -> None:
    pack = get_pack("CH")
    assert pack.sources
    assert all(s.startswith("https://") for s in pack.sources)
    hosts = {s.split("/")[2] for s in pack.sources}
    # Federal sources, plus the eCH e-government standard for the UID check digit weights.
    assert all(h.endswith(".admin.ch") or h == "www.ech.ch" for h in hosts), hosts
