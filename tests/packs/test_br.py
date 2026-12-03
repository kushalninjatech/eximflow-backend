"""Brazil pack (#49, ADR 0326): CNPJ numeric and alphanumeric, CPF, RADAR and IE, the facts.

Check digits here come from an independent reference implementation written from Serpro's
worked tables (explicit weight lists), not from the pack's own code. Synthetic numbers only,
apart from Receita Federal's published examples (12.ABC.345/01DE-35, 12.345.678/0001-95,
12.345.678/000A-08).
"""

from __future__ import annotations

import random
import string
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.setup_constants import TaxIdStatus
from app.core.tenancy import TenantContext
from app.packs.base import ChecksumStatus, TaxIdHolder
from app.packs.br.tax_ids import cnpj_check_digits, cpf_check_digits
from app.packs.facts import RECORDS, FactStatus, Weekday
from app.packs.registry import get_pack, has_deep_pack, list_packs
from app.packs.tax_id_check import assess_tax_id
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from app.validators.result import Severity
from tests.packs.pack_contents import problems

BR = get_pack("BR")
ALNUM = string.digits + string.ascii_uppercase

# Serpro, "Cálculo dos dígitos verificadores de CNPJ alfanumérico", pages 3-4.
DV1_WEIGHTS = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
DV2_WEIGHTS = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)


def _ref_dv(chars: str, weights: tuple[int, ...]) -> str:
    total = sum((ord(c) - 48) * w for c, w in zip(chars, weights, strict=True))
    rest = total % 11
    return "0" if rest in (0, 1) else str(11 - rest)


def ref_cnpj(body: str) -> str:
    dv1 = _ref_dv(body, DV1_WEIGHTS)
    return body + dv1 + _ref_dv(body + dv1, DV2_WEIGHTS)


def ref_cpf(body: str) -> str:
    dv1 = _ref_dv(body, (10, 9, 8, 7, 6, 5, 4, 3, 2))
    return body + dv1 + _ref_dv(body + dv1, (11, 10, 9, 8, 7, 6, 5, 4, 3, 2))


def synth_cnpj(rng: random.Random, alphabet: str = ALNUM) -> str:
    return ref_cnpj("".join(rng.choices(alphabet, k=12)))


def synth_cpf(rng: random.Random) -> str:
    return ref_cpf("".join(rng.choices(string.digits, k=9)))


def punctuate(cnpj: str) -> str:
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"


def _other(char: str, rng: random.Random, alphabet: str) -> str:
    return rng.choice([c for c in alphabet if c != char])


# --- AC1: the pack resolves and the endpoint serves it

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class _Enabled:
    async def codes(self) -> list[str]:
        return ["BR"]


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="BR", timezone="America/Sao_Paulo")


@pytest.fixture
def br_service(app: FastAPI) -> Iterator[None]:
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


@pytest.mark.usefixtures("br_service")
async def test_ac1_br_resolves_and_endpoint(client: httpx.AsyncClient) -> None:
    assert BR.code == "BR"
    assert get_pack("br").name == "Brazil"
    assert has_deep_pack("BR")
    assert BR in list_packs()
    assert (BR.default_currency, BR.fiscal_year_start_month) == ("BRL", 1)
    assert BR.tariff.name == "NCM (Nomenclatura Comum do Mercosul)"
    assert (BR.tariff.import_digits, BR.tariff.export_digits) == ((8,), (8,))
    assert BR.validate_tariff_code("0901.21.00").ok

    r = await client.get("/api/v1/country-packs/BR")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["name"], body["home"]) == ("BR", "Brazil", True)
    assert body["calendar"][0]["holiday_country"] == "BR"
    assert body["residency"]["suggested_cells"] == ["us-1"]
    assert body["residency"]["rules"][0]["code"] == "LGPD_INTERNATIONAL_TRANSFER"
    assert body["document_languages"][0]["languages"] == ["pt"]
    for fact in (*body["calendar"], *body["residency"]["rules"], *body["document_languages"]):
        assert (fact["status"], bool(fact["verify"])) == ("to_verify", True)

    listing = await client.get("/api/v1/country-packs")
    assert listing.status_code == 200, listing.text
    codes = [item["code"] for item in listing.json()["items"]]
    assert "BR" in codes


# --- AC2: numeric CNPJ


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.345.678/0001-95", "12345678000195"),  # Receita's FAQ, question 17
        ("12345678000195", "12345678000195"),
        (" 11.222.333/0001-81 ", "11222333000181"),  # computed synthetic
        ("11 222 333 0001 81", "11222333000181"),
    ],
)
def test_ac2_numeric_cnpj(raw: str, expected: str) -> None:
    result = BR.validate_tax_id("CNPJ", raw)
    assert result.ok
    assert not result.warnings
    assert result.value == expected
    assert len(result.value) == 14


def test_ac2_numeric_cnpj_synthetic_and_wrong_dv() -> None:
    rng = random.Random("br-cnpj-numeric")
    for _ in range(200):
        good = synth_cnpj(rng, string.digits)
        assert BR.validate_tax_id("CNPJ", punctuate(good)).value == good
        assert cnpj_check_digits(good[:12]) == good[12:]
        for pos in (12, 13):
            bad = good[:pos] + _other(good[pos], rng, string.digits) + good[pos + 1 :]
            result = BR.validate_tax_id("CNPJ", bad)
            assert not result.ok, bad
            assert result.code is ValidationCode.TAX_ID_CHECKSUM
            assert result.errors[0].severity is Severity.ERROR


def test_ac2_repeated_and_misshapen_cnpj_fail() -> None:
    # One repeated character passes modulus 11; no Receita rule refuses it, so it only warns.
    repeated = BR.validate_tax_id("CNPJ", "00.000.000/0000-00")
    assert (repeated.ok, repeated.value) == (True, "00000000000000")
    assert [w.code for w in repeated.warnings] == [ValidationCode.TAX_ID_FORMAT]
    assert "all 14 characters are the same" in repeated.warnings[0].message
    assert assess_tax_id("BR", "CNPJ", "00000000000000").status is TaxIdStatus.FORMAT_CHECKED
    for raw in ("", "1234567800019", "123456780001955", "12.345.678/0001-9A", "12ABC34501D!35"):
        result = BR.validate_tax_id("CNPJ", raw)
        assert not result.ok, raw
        assert result.code in (ValidationCode.REQUIRED, ValidationCode.TAX_ID_FORMAT)


# --- AC3: alphanumeric CNPJ


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.ABC.345/01DE-35", "12ABC34501DE35"),  # Receita and Serpro worked example
        ("12ABC34501DE35", "12ABC34501DE35"),
        ("12.abc.345/01de-35", "12ABC34501DE35"),  # lower case normalises to upper case
        ("12.345.678/000A-08", "12345678000A08"),  # Receita's FAQ, question 23 (Ex3)
    ],
)
def test_ac3_alphanumeric_cnpj(raw: str, expected: str) -> None:
    result = BR.validate_tax_id("CNPJ", raw)
    assert result.ok, result.issues
    assert not result.warnings
    assert result.value == expected
    a = assess_tax_id("BR", "cnpj", raw)
    assert (a.status, a.value) == (TaxIdStatus.VERIFIED, expected)


@pytest.mark.parametrize(
    "raw",
    [
        "12.ABC.345/01DE-34",  # wrong second DV
        "12.ABC.345/01DE-45",  # wrong first DV
        "12.ABD.345/01DE-35",  # one body letter changed
        "13.ABC.345/01DE-35",  # one body digit changed
        "12.ABC.345/01DF-35",
    ],
)
def test_ac3_alphanumeric_cnpj_one_change_fails(raw: str) -> None:
    result = BR.validate_tax_id("CNPJ", raw)
    assert not result.ok
    assert result.code is ValidationCode.TAX_ID_CHECKSUM
    assert assess_tax_id("BR", "CNPJ", raw).status is TaxIdStatus.INVALID


def _undetectable(old: str, new: str) -> bool:
    """Receita's modulus 11 over values 0-42 can't see a change by a multiple of 11 (1 <-> G <-> R,
    0 <-> B <-> M <-> X...): the weights 2-9 are prime to 11, every other change is caught."""
    return (ord(new) - ord(old)) % 11 == 0


def test_ac3_every_single_change_to_the_example_fails() -> None:
    example = "12ABC34501DE35"
    for pos, char in enumerate(example):
        alphabet = ALNUM if pos < 12 else string.digits
        for other in alphabet:
            if other == char:
                continue
            changed = example[:pos] + other + example[pos + 1 :]
            result = BR.validate_tax_id("CNPJ", changed)
            # The spec's own blind spot: such a number is valid by Receita's rule too.
            assert result.ok is _undetectable(char, other), changed
            assert result.ok is (ref_cnpj(changed[:12]) == changed), changed


def test_ac3_alphanumeric_synthetic_matches_reference() -> None:
    rng = random.Random("br-cnpj-alnum")
    for _ in range(500):
        good = synth_cnpj(rng)
        assert cnpj_check_digits(good[:12]) == good[12:], good
        assert BR.validate_tax_id("CNPJ", punctuate(good).lower()).value == good
        pos = rng.randrange(12)
        other = rng.choice([c for c in ALNUM if c != good[pos] and not _undetectable(good[pos], c)])
        bad = good[:pos] + other + good[pos + 1 :]
        assert BR.validate_tax_id("CNPJ", bad).code is ValidationCode.TAX_ID_CHECKSUM, bad


def test_ac3_letters_are_refused_in_the_check_digits() -> None:
    result = BR.validate_tax_id("CNPJ", "12ABC34501DE3A")
    assert result.code is ValidationCode.TAX_ID_FORMAT


def test_check_digit_helpers_refuse_bad_bodies() -> None:
    with pytest.raises(ValueError, match="CNPJ body"):
        cnpj_check_digits("12ABC34501D")
    with pytest.raises(ValueError, match="CNPJ body"):
        cnpj_check_digits("12ABC34501D!")
    with pytest.raises(ValueError, match="CPF body"):
        cpf_check_digits("12345678A")


# --- AC4: CPF


def test_ac4_cpf() -> None:
    cpf = BR.tax_id_type("CPF")
    assert cpf is not None
    assert (cpf.holder, cpf.checksum, cpf.on_trade_documents) == (
        TaxIdHolder.INDIVIDUAL,
        ChecksumStatus.UNOFFICIAL,
        False,
    )
    ok = BR.validate_tax_id("CPF", "123.456.789-09")
    assert (ok.ok, ok.value, ok.warnings) == (True, "12345678909", ())
    rng = random.Random("br-cpf")
    for _ in range(200):
        good = synth_cpf(rng)
        if len(set(good)) == 1:
            continue
        assert cpf_check_digits(good[:9]) == good[9:]
        assert BR.validate_tax_id("CPF", f"{good[:3]}.{good[3:6]}.{good[6:9]}-{good[9:]}").value
        for pos in (9, 10):
            bad = good[:pos] + _other(good[pos], rng, string.digits) + good[pos + 1 :]
            result = BR.validate_tax_id("CPF", bad)
            # Unofficial algorithm (no Receita publication found): a mismatch warns.
            assert result.ok, bad
            assert result.warnings, bad
            assert result.warnings[0].code is ValidationCode.TAX_ID_CHECKSUM
            assert assess_tax_id("BR", "CPF", bad).status is TaxIdStatus.FORMAT_CHECKED


@pytest.mark.parametrize("digit", list(string.digits))
def test_ac4_repeated_digit_cpfs_warn(digit: str) -> None:
    raw = f"{digit * 3}.{digit * 3}.{digit * 3}-{digit * 2}"
    assert ref_cpf(digit * 9) == digit * 11  # they pass modulus 11...
    result = BR.validate_tax_id("CPF", raw)
    # ...and only warn: SIPREV RV_01 refuses them, but no Receita Federal rule is cited.
    assert (result.ok, result.value) == (True, digit * 11)
    assert [w.code for w in result.warnings] == [ValidationCode.TAX_ID_FORMAT]
    assert "all 11 digits are the same" in result.warnings[0].message
    assert "like 123.456.789-09" not in result.warnings[0].message
    assessed = assess_tax_id("BR", "CPF", raw)
    assert assessed.status is TaxIdStatus.FORMAT_CHECKED
    assert assessed.issue is not None


@pytest.mark.parametrize("raw", ["", "1234567890", "123456789012", "123.456.789-0X"])
def test_ac4_misshapen_cpf_fails(raw: str) -> None:
    result = BR.validate_tax_id("CPF", raw)
    assert not result.ok
    assert result.code in (ValidationCode.REQUIRED, ValidationCode.TAX_ID_FORMAT)


# --- AC5: registrations, contents and provenance


def test_ac5_registrations_and_contents_clean() -> None:
    assert problems(BR) == []
    radar = BR.registration_type("radar")
    ie = BR.registration_type("IE")
    assert radar is not None
    assert ie is not None
    assert radar.name == "Habilitação no Siscomex (RADAR)"
    for modality in ("Expressa", "Limitada", "Ilimitada"):
        assert modality in radar.hint
    assert "USD 50,000" in radar.hint
    assert "USD 150,000" in radar.hint
    assert (radar.expires, radar.multiple) == (False, False)
    assert ie.name == "Inscrição Estadual"
    assert ie.hint
    assert ie.multiple
    assert not ie.expires
    # The tax ids are registrations too: CNPJ prints on trade documents, CPF never does.
    cnpj = BR.registration_type("CNPJ")
    cpf = BR.registration_type("CPF")
    assert cnpj is not None
    assert cnpj.on_trade_documents
    assert cpf is not None
    assert not cpf.on_trade_documents
    cnpj_type = BR.tax_id_type("CNPJ")
    assert cnpj_type is not None
    assert (cnpj_type.holder, cnpj_type.checksum) == (TaxIdHolder.BUSINESS, ChecksumStatus.VERIFIED)


def test_ac5_every_fact_is_to_verify_with_url_and_access_date() -> None:
    facts = list(BR.facts())
    assert facts
    for fact in facts:
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY
        assert p.verify
        assert "Brazil" in p.verify
        assert any(s.startswith("https://") and "(read 2026-12-03)" in s for s in p.sources)
    keys = {key for key, _ in BR.keyed_facts()}
    assert keys == {
        "calendar",
        "residency:LGPD_INTERNATIONAL_TRANSFER",
        "document_language:RECORDS",
    }


def test_ac5_facts_say_what_they_hold() -> None:
    cal = BR.calendar[0]
    assert (cal.weekend, cal.holiday_country, cal.holiday_subdivision) == (
        (Weekday.SAT, Weekday.SUN),
        "BR",
        None,
    )
    assert any("state and municipal" in n for n in cal.notes)
    assert BR.residency is not None
    rule = BR.residency.rules[0]
    assert "art. 33" in rule.legal_basis
    assert not rule.records_in_country
    lang = BR.document_languages[0]
    assert (lang.document, lang.languages) == (RECORDS, ("pt",))
    assert BR.numbering == ()  # NF-e numbering belongs to the NF-e ticket


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("EXPRESSA", "EXPRESSA"), ("limitada", "LIMITADA"), (" Ilimitada ", "ILIMITADA")],
)
def test_ac5_radar_records_the_modality(raw: str, expected: str) -> None:
    assert BR.validate_registration("RADAR", raw).value == expected


@pytest.mark.parametrize("raw", ["", "PESSOA FISICA", "12.345.678/0001-95", "ILIMITADA2"])
def test_ac5_radar_refuses_other_values(raw: str) -> None:
    assert not BR.validate_registration("RADAR", raw).ok


def test_ac5_ie_is_free_text_per_state() -> None:
    assert BR.validate_registration("IE", " 123.456.789.110 ").value == "123.456.789.110"
    assert not BR.validate_registration("IE", "  ").ok
    assert not BR.validate_registration("IE", "9" * 65).ok
