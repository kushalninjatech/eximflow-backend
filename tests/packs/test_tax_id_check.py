"""Party tax ids assessed by the party's country pack (ADR 0119 §1): every pack, every type.

Synthetic numbers only (`tests/packs/synth.py`: random bodies completed with each scheme's own
algorithm).
"""

from __future__ import annotations

import random
import string
from collections.abc import Callable

import pytest

from app.core.setup_constants import UNTYPED_TAX_IDS, TaxIdCheck, TaxIdStatus
from app.packs.base import ChecksumStatus
from app.packs.eu.vat import MEMBER_STATES, validate_vat
from app.packs.registry import get_pack, list_packs
from app.packs.tax_id_check import allowed_types, assess_tax_id, assess_tax_ids
from app.validators.codes import ValidationCode
from tests.packs import synth
from tests.packs.pack_baseline import NO_PACK_CODES


def _tw_ubn_any(rng: random.Random) -> str:
    return rng.choice((synth.tw_ubn_not_seven, synth.tw_ubn_with_seven))(rng)


type Gen = Callable[[random.Random], str]


def _fixed(value: str) -> Gen:
    return lambda _rng: value


def _bump_last_digit(value: str) -> str:
    """The same id with its check character changed (always a different digit)."""
    last = value[-1]
    if last.isdigit():
        return value[:-1] + str((int(last) + 1) % 10)
    return value[:-1] + ("A" if last != "A" else "B")


def _bump_first_digit(value: str) -> str:
    """JP corporate numbers carry the check digit (1-9) first."""
    return str(int(value[0]) % 9 + 1) + value[1:]


# (country, type, generator of a valid synthetic id, expected status) for every tax-id type of
# every non-EU pack on main. Append-only for new-pack tickets: a pack that declares tax-id types
# appends their cases here (and to BAD_FORMAT, BAD_CHECK_DIGIT, UNOFFICIAL as they apply);
# `test_every_pack_type_is_covered_here` fails until it does.
GOOD: list[tuple[str, str, Gen, TaxIdStatus]] = [
    ("IN", "GSTIN", synth.gstin, TaxIdStatus.VERIFIED),
    ("IN", "PAN", synth.pan, TaxIdStatus.FORMAT_CHECKED),
    ("IN", "IEC", synth.pan, TaxIdStatus.FORMAT_CHECKED),
    ("AE", "TRN", _fixed("100123456700003"), TaxIdStatus.FORMAT_CHECKED),
    ("US", "EIN", synth.ein, TaxIdStatus.FORMAT_CHECKED),
    ("CA", "BN", synth.bn9, TaxIdStatus.FORMAT_CHECKED),
    ("MX", "RFC", synth.rfc, TaxIdStatus.FORMAT_CHECKED),
    ("CN", "USCC", synth.uscc, TaxIdStatus.VERIFIED),
    ("VN", "MST", synth.mst, TaxIdStatus.FORMAT_CHECKED),
    ("ID", "NPWP", synth.npwp15, TaxIdStatus.FORMAT_CHECKED),
    ("TH", "TIN", synth.th_tin, TaxIdStatus.FORMAT_CHECKED),
    ("BD", "BIN", _fixed("000123456-0101"), TaxIdStatus.FORMAT_CHECKED),
    ("BD", "ETIN", _fixed("123456789012"), TaxIdStatus.FORMAT_CHECKED),
    ("KR", "BRN", synth.kr_brn, TaxIdStatus.FORMAT_CHECKED),
    ("JP", "CORPORATE_NUMBER", synth.jp_corporate, TaxIdStatus.VERIFIED),
    ("ZA", "VAT", lambda r: synth.luhn10(r, "4"), TaxIdStatus.FORMAT_CHECKED),
    ("ZA", "INCOME_TAX", lambda r: synth.luhn10(r, "01239"), TaxIdStatus.VERIFIED),
    ("KE", "PIN", _fixed("A123456789Z"), TaxIdStatus.FORMAT_CHECKED),
    ("NG", "TAX_ID", _fixed("12345678-0001"), TaxIdStatus.FORMAT_CHECKED),
    ("EG", "TRN", _fixed("123-456-789"), TaxIdStatus.FORMAT_CHECKED),
    ("MA", "ICE", synth.ice, TaxIdStatus.VERIFIED),
    # GB VAT: modulus 97 on the first 9 digits (classic and 9755 series), synthetic (#27).
    ("GB", "VAT", _fixed("GB123456782"), TaxIdStatus.FORMAT_CHECKED),
    ("GB", "VAT", _fixed("123456727"), TaxIdStatus.FORMAT_CHECKED),
    ("GB", "CRN", _fixed("SC123456"), TaxIdStatus.FORMAT_CHECKED),
    ("GB", "UTR", _fixed("1234567890"), TaxIdStatus.FORMAT_CHECKED),
    # --- #49 BR pack (Receita Federal's published examples; synthetic CPF)
    ("BR", "CNPJ", _fixed("12.345.678/0001-95"), TaxIdStatus.VERIFIED),
    ("BR", "CNPJ", _fixed("12.ABC.345/01DE-35"), TaxIdStatus.VERIFIED),
    ("BR", "CPF", _fixed("123.456.789-09"), TaxIdStatus.FORMAT_CHECKED),
    # --- #68 CH pack: the BFS's own example UID (UIDV commentary), modulus 11 check (UNOFFICIAL)
    ("CH", "UID", _fixed("CHE-999.999.996"), TaxIdStatus.FORMAT_CHECKED),
    ("CH", "VAT", _fixed("CHE-999.999.996 MWST"), TaxIdStatus.FORMAT_CHECKED),
    # --- #79 TR pack (unofficial check digits: a valid id is format-checked)
    ("TR", "VKN", _fixed("1872446707"), TaxIdStatus.FORMAT_CHECKED),
    ("TR", "TCKN", _fixed("47953679976"), TaxIdStatus.FORMAT_CHECKED),
    # --- #92 SA pack
    (
        "SA",
        "VAT",
        lambda r: "3" + "".join(r.choices(string.digits, k=13)) + "3",
        TaxIdStatus.FORMAT_CHECKED,
    ),
    ("SA", "CRN", _fixed("1010123456"), TaxIdStatus.FORMAT_CHECKED),
    ("SA", "UNIFIED_700", _fixed("7001234567"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #92
    # --- #48 HK pack (BRN: 8 digits, no check digit)
    ("HK", "BRN", _fixed("12345678"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #48
    # --- #144 TW pack (UBN: divisible by 5, UNOFFICIAL)
    ("TW", "UBN", _tw_ubn_any, TaxIdStatus.FORMAT_CHECKED),
    ("TW", "UBN", _fixed("10458574"), TaxIdStatus.FORMAT_CHECKED),  # 7th digit 7
    # --- end #144
    # --- #135 KR pack (corporate registration number: unofficial check digit)
    ("KR", "CORPORATE_REGISTRATION_NUMBER", synth.kr_crn, TaxIdStatus.FORMAT_CHECKED),
    # --- end #135
    # --- #117 JP pack (unofficial check digit: a valid number is format-checked)
    (
        "JP",
        "QUALIFIED_INVOICE_ISSUER",
        lambda r: "T" + synth.jp_corporate(r),
        TaxIdStatus.FORMAT_CHECKED,
    ),
    # --- #160 SG pack (UEN: three shapes, no published check letter)
    ("SG", "UEN", _fixed("53499999X"), TaxIdStatus.FORMAT_CHECKED),
    ("SG", "UEN", _fixed("201912345K"), TaxIdStatus.FORMAT_CHECKED),
    ("SG", "UEN", _fixed("T09LL0001B"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #160
    # --- #212 MY pack (TIN: prefix + digits, no check digit)
    ("MY", "TIN", _fixed("C2584563200"), TaxIdStatus.FORMAT_CHECKED),
    ("MY", "TIN", _fixed("IG12345678901"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #212
    # --- #243 PH pack (TIN: 9 digits + 3- or 5-digit branch, no check digit)
    ("PH", "TIN", _fixed("123-456-789-000"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #243
    # --- #341 AU pack (ABN and ACN check digits are UNOFFICIAL until an expert upgrades them)
    ("AU", "ABN", _fixed("51 824 753 556"), TaxIdStatus.FORMAT_CHECKED),
    ("AU", "ACN", _fixed("004 085 616"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #341
    # --- #307 LK pack (TIN: 9 digits, no check digit)
    ("LK", "TIN", _fixed("123456789"), TaxIdStatus.FORMAT_CHECKED),
    # --- end #307
]

# Ids in the right shape whose published check digit is wrong: refused.
BAD_CHECK_DIGIT: list[tuple[str, str, Gen, Callable[[str], str]]] = [
    ("IN", "GSTIN", synth.gstin, _bump_last_digit),
    ("CN", "USCC", synth.uscc, _bump_last_digit),
    ("JP", "CORPORATE_NUMBER", synth.jp_corporate, _bump_first_digit),
    ("ZA", "INCOME_TAX", lambda r: synth.luhn10(r, "01239"), _bump_last_digit),
    ("MA", "ICE", synth.ice, _bump_last_digit),
    # --- #49 BR pack
    ("BR", "CNPJ", _fixed("12.345.678/0001-95"), _bump_last_digit),
    ("BR", "CNPJ", _fixed("12.ABC.345/01DE-35"), _bump_last_digit),
]

# Ids of the wrong shape, one per type: refused at the format stage.
BAD_FORMAT: list[tuple[str, str, str]] = [
    ("IN", "GSTIN", "27AAPFU0939F1Z"),
    ("IN", "PAN", "AAAAA99999"),
    ("IN", "IEC", "12345"),
    ("AE", "TRN", "10012345670000"),
    ("US", "EIN", "12345678"),
    ("CA", "BN", "12345678"),
    ("MX", "RFC", "AB12"),
    ("CN", "USCC", "12345"),
    ("VN", "MST", "123"),
    ("ID", "NPWP", "1234"),
    ("TH", "TIN", "9000000000000"),
    ("BD", "BIN", "12345678"),
    ("BD", "ETIN", "12345678901"),
    ("KR", "BRN", "12345"),
    ("JP", "CORPORATE_NUMBER", "12345"),
    ("ZA", "VAT", "1234567890"),
    ("ZA", "INCOME_TAX", "12345"),
    ("KE", "PIN", "B123456789Z"),
    ("NG", "TAX_ID", "123456789"),
    ("EG", "TRN", "12345678"),
    ("MA", "ICE", "12345"),
    ("GB", "VAT", "GB12345678"),
    ("GB", "CRN", "1234567"),
    ("GB", "UTR", "123456789"),
    # --- #49 BR pack
    ("BR", "CNPJ", "12ABC34501DE3"),
    ("BR", "CPF", "1234567890"),
    # --- #68 CH pack
    ("CH", "UID", "CHE-999.999.99"),
    ("CH", "VAT", "CHE-999.999.996 VAT"),
    # --- #79 TR pack
    ("TR", "VKN", "187244670"),
    ("TR", "TCKN", "07953679976"),
    # --- #92 SA pack
    ("SA", "VAT", "310012345600002"),
    ("SA", "CRN", "101012345"),
    ("SA", "UNIFIED_700", "1001234567"),
    # --- end #92
    # --- #48 HK pack
    ("HK", "BRN", "1234567"),
    # --- end #48
    # --- #144 TW pack
    ("TW", "UBN", "1234567"),
    ("TW", "UBN", "1234567A"),
    # --- end #144
    # --- #135 KR pack
    # --- end #135
    # --- #117 JP pack
    ("JP", "QUALIFIED_INVOICE_ISSUER", "1234567890123"),
    # --- #160 SG pack
    ("SG", "UEN", "2019123456"),
    # --- end #160
    # --- #212 MY pack
    ("MY", "TIN", "X123"),
    # --- end #212
    # --- #243 PH pack
    ("PH", "TIN", "123456789"),
    # --- end #243
    # --- #341 AU pack
    ("AU", "ABN", "5182475355"),
    ("AU", "ACN", "00408561"),
    # --- end #341
    # --- #307 LK pack
    ("LK", "TIN", "12345678"),
    # --- end #307
]

# Schemes whose check digit is widely used but unpublished: a mismatch warns, never blocks.
UNOFFICIAL: list[tuple[str, str, Gen, Callable[[str], str]]] = [
    ("CA", "BN", synth.bn9, _bump_last_digit),
    ("ZA", "VAT", lambda r: synth.luhn10(r, "4"), _bump_last_digit),
    ("KR", "BRN", synth.kr_brn, _bump_last_digit),
    ("GB", "VAT", _fixed("GB123456782"), _bump_last_digit),
    # --- #49 BR pack
    ("BR", "CPF", _fixed("123.456.789-09"), _bump_last_digit),
    # --- #68 CH pack
    ("CH", "UID", _fixed("CHE999999996"), _bump_last_digit),
    ("CH", "VAT", _fixed("CHE999999996MWST"), lambda v: v.replace("996", "997")),
    # --- #79 TR pack
    ("TR", "VKN", _fixed("1872446707"), _bump_last_digit),
    ("TR", "TCKN", _fixed("47953679976"), _bump_last_digit),
    # --- #144 TW pack (the FIA divisible-by-5 rule, not an official check digit)
    ("TW", "UBN", synth.tw_ubn_not_seven, _bump_last_digit),
    # --- end #144
    # --- #174 TH pack: the 13-digit TIN check digit is not published
    ("TH", "TIN", synth.th_tin, _bump_last_digit),
    ("TH", "TIN", _fixed("0105556012341"), _bump_last_digit),
    # --- end #174
    # --- #135 KR pack
    ("KR", "CORPORATE_REGISTRATION_NUMBER", synth.kr_crn, _bump_last_digit),
    # --- end #135
    # --- #117 JP pack: sole proprietors' numbers are not Corporate Numbers, so it only warns
    (
        "JP",
        "QUALIFIED_INVOICE_ISSUER",
        lambda r: "T" + synth.jp_corporate(r),
        lambda v: v[0] + _bump_first_digit(v[1:]),
    ),
    # --- #189 VN pack (MST check digit unofficial)
    ("VN", "MST", synth.mst, _bump_last_digit),
    # --- end #189
    # --- #341 AU pack
    ("AU", "ABN", _fixed("51 824 753 556"), _bump_last_digit),
    ("AU", "ACN", _fixed("004 085 616"), _bump_last_digit),
    # --- end #341
]


def test_every_pack_type_is_covered_here() -> None:
    """A new pack or tax-id type must come with assessment cases (no silent gaps)."""
    covered = {(c, t) for c, t, _, _ in GOOD}
    declared = {
        (p.code, t.code) for p in list_packs() if p.code not in ("_global", "EU") for t in p.tax_ids
    }
    assert declared == covered


def test_every_type_declares_its_rule() -> None:
    for pack in list_packs():
        for t in pack.tax_ids:
            assert t.checksum in ChecksumStatus
            a = assess_tax_id(pack.code if pack.code != "EU" else "DE", t.code, "")
            assert a.status is TaxIdStatus.INVALID  # empty is never accepted
            assert a.check is not TaxIdCheck.NONE


@pytest.mark.parametrize(("country", "kind", "gen", "status"), GOOD)
def test_valid_synthetic_ids(country: str, kind: str, gen: Gen, status: TaxIdStatus) -> None:
    rng = random.Random(f"{country}-{kind}")
    for _ in range(25):
        raw = gen(rng)
        a = assess_tax_id(country, kind.lower(), f" {raw} ")
        assert a.status is status, (raw, a.issue)
        assert a.ok
        assert a.type == kind
        assert a.issue is None
        assert a.name
        expected_check = TaxIdCheck.CHECK_DIGIT if status is TaxIdStatus.VERIFIED else a.check
        assert a.check is expected_check
        assert a.stored() == {"type": kind, "value": a.value, "status": status.value}


@pytest.mark.parametrize(("country", "kind", "gen", "mutate"), BAD_CHECK_DIGIT)
def test_wrong_published_check_digit_is_invalid(
    country: str, kind: str, gen: Gen, mutate: Callable[[str], str]
) -> None:
    rng = random.Random(f"bad-{country}-{kind}")
    for _ in range(25):
        a = assess_tax_id(country, kind, mutate(gen(rng)))
        assert a.status is TaxIdStatus.INVALID
        assert a.issue is not None
        assert a.issue.code is ValidationCode.TAX_ID_CHECKSUM
        assert a.issue.severity.value == "error"
        assert a.check is TaxIdCheck.CHECK_DIGIT


@pytest.mark.parametrize(("country", "kind", "raw"), BAD_FORMAT)
def test_wrong_shape_is_invalid(country: str, kind: str, raw: str) -> None:
    a = assess_tax_id(country, kind, raw)
    assert a.status is TaxIdStatus.INVALID
    assert a.issue is not None
    assert a.issue.code in (ValidationCode.TAX_ID_FORMAT, ValidationCode.TAX_ID_PREFIX)
    assert not a.unknown_type


@pytest.mark.parametrize(("country", "kind", "gen", "mutate"), UNOFFICIAL)
def test_unofficial_check_digit_mismatch_warns(
    country: str, kind: str, gen: Gen, mutate: Callable[[str], str]
) -> None:
    rng = random.Random(f"warn-{country}-{kind}")
    raw = mutate(gen(rng))
    a = assess_tax_id(country, kind, raw)
    assert a.ok
    assert a.status is TaxIdStatus.FORMAT_CHECKED
    assert a.check is TaxIdCheck.UNOFFICIAL_CHECK_DIGIT
    assert a.issue is not None
    assert a.issue.severity.value == "warning"


# --- the EU: every member state's VAT rules (plus XI, Northern Ireland)

D = string.digits


def _eu_vat(prefix: str, rng: random.Random) -> str:
    """A synthetic VAT number that the member state's algorithm accepts (search, seeded)."""
    for _ in range(20000):
        length = rng.choice([8, 9, 10, 11, 12])
        body = "".join(rng.choices(D, k=length))
        candidates = [body, "U" + body[:8], body[:8] + rng.choice(string.ascii_uppercase)]
        if prefix == "ES":
            candidates.append(rng.choice("ABCDEFGHJ") + body[:7] + rng.choice(D))
        if prefix == "IE":
            candidates.append(body[:7] + rng.choice("ABCDEFGHW"))
        if prefix == "NL":
            candidates.append(body[:9] + "B" + body[:2])
        if prefix == "FR":
            candidates.append(body[:2] + "".join(rng.choices(D, k=9)))
        for c in candidates:
            r = validate_vat(prefix + c)
            if r.ok and not r.warnings:
                return prefix + c
    raise AssertionError(f"no synthetic VAT number found for {prefix}")


EU_STATES = sorted({*MEMBER_STATES, "XI"})


@pytest.mark.parametrize("country", EU_STATES)
def test_eu_vat_per_member_state(country: str) -> None:
    prefix = "EL" if country == "GR" else country
    value = _eu_vat(prefix, random.Random(country))
    a = assess_tax_id(country, "VAT", value)
    assert a.ok, (value, a.issue)
    assert a.status in (TaxIdStatus.VERIFIED, TaxIdStatus.FORMAT_CHECKED)
    assert a.type == "VAT"
    assert a.check is TaxIdCheck.CHECK_DIGIT


@pytest.mark.parametrize("country", ["DE", "FR", "IT", "ES", "AT", "BE", "PL"])
def test_eu_vat_with_wrong_check_digit(country: str) -> None:
    value = _eu_vat(country, random.Random(country))
    a = assess_tax_id(country, "VAT", _bump_last_digit(value))
    assert a.status is TaxIdStatus.INVALID


def test_eu_eori_is_format_only() -> None:
    a = assess_tax_id("DE", "EORI", "DE123456789012345")
    assert a.status is TaxIdStatus.FORMAT_CHECKED
    assert a.check is TaxIdCheck.FORMAT


# --- untyped ids, unknown types and countries without a pack that knows tax ids


@pytest.mark.parametrize("kind", sorted(UNTYPED_TAX_IDS))
@pytest.mark.parametrize("country", ["IN", "DE", "US", "AQ", "HM", "ZZ", None])
def test_untyped_ids_are_unverified(kind: str, country: str | None) -> None:
    a = assess_tax_id(country, kind.lower(), " 12-34 5 ")
    assert a.status is TaxIdStatus.UNVERIFIED
    assert a.check is TaxIdCheck.NONE
    assert a.value == "12345"
    assert a.issue is None


@pytest.mark.parametrize("country", [*NO_PACK_CODES, "ZZ"])
def test_countries_without_a_deep_pack_accept_any_type_unverified(country: str) -> None:
    """`_global` knows no national ids: an explicit "unknown" rule, never a rejection."""
    assert get_pack(country).code == "_global"
    a = assess_tax_id(country, "CNPJ", "12.345.678/0001-95")
    assert a.status is TaxIdStatus.UNVERIFIED
    assert a.ok
    assert a.type == "CNPJ"
    assert a.value == "12345678000195"


def test_unknown_type_in_a_pack_country_is_invalid() -> None:
    a = assess_tax_id("IN", "VAT", "DE987654328")
    assert a.status is TaxIdStatus.INVALID
    assert a.unknown_type
    assert a.issue is not None
    assert a.issue.code is ValidationCode.TAX_ID_TYPE_UNKNOWN
    assert "India" in a.issue.message


def test_allowed_types_lists_pack_types_then_untyped() -> None:
    assert allowed_types(get_pack("IN")) == ("GSTIN", "IEC", "PAN", "OTHER", "TAX")
    assert allowed_types(get_pack("AQ")) == ("OTHER", "TAX")


def test_assess_many_keeps_order_and_ignores_extra_keys() -> None:
    gst = synth.gstin(random.Random(1))
    out = assess_tax_ids(
        "IN",
        [
            {"type": "GSTIN", "value": gst, "status": "invalid"},
            {"type": "TAX", "value": "x-1"},
            {"type": "PAN", "value": "nope"},
        ],
    )
    assert [a.status for a in out] == [
        TaxIdStatus.VERIFIED,
        TaxIdStatus.UNVERIFIED,
        TaxIdStatus.INVALID,
    ]
