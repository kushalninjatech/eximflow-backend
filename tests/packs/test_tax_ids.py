"""Tax ids of the non-EU packs, with synthetic numbers and an independent oracle (python-stdnum)
where one exists."""

from __future__ import annotations

import random
import string
from collections.abc import Callable

import pytest
from stdnum.ca import bn as std_bn
from stdnum.cn import uscc as std_uscc
from stdnum.eg import tn as std_eg
from stdnum.id import npwp as std_npwp
from stdnum.jp import cn as std_jp
from stdnum.ke import pin as std_ke
from stdnum.kr import brn as std_brn
from stdnum.ma import ice as std_ice
from stdnum.mx import rfc as std_rfc
from stdnum.th import tin as std_th
from stdnum.us import ein as std_ein
from stdnum.vn import mst as std_mst
from stdnum.za import tin as std_za

from app.packs.ae.pack import validate_trn
from app.packs.bd.pack import validate_bin, validate_etin
from app.packs.ca.pack import validate_bn
from app.packs.cn.pack import USCC_ALPHABET, uscc_check_char, validate_uscc
from app.packs.eg.pack import validate_tax_registration_number
from app.packs.id.pack import npwp16, validate_npwp
from app.packs.jp.pack import corporate_number_check_digit, validate_corporate_number
from app.packs.ke.pack import validate_pin
from app.packs.kr.identity import validate_brn
from app.packs.ma.pack import validate_ice
from app.packs.mx.pack import rfc_check_char, validate_rfc
from app.packs.ng.pack import validate_tax_id as validate_ng_tax_id
from app.packs.registry import get_pack
from app.packs.th.pack import validate_tin
from app.packs.us.pack import VALID_EIN_PREFIXES, format_ein, validate_ein
from app.packs.vn.pack import validate_mst
from app.packs.za.pack import validate_income_tax_reference
from app.packs.za.pack import validate_vat as validate_za_vat
from app.validators.codes import ValidationCode
from app.validators.result import Result
from tests.packs import synth

D, L = string.digits, string.ascii_uppercase
type Validator = Callable[[str], Result[str]]


def _rand(chars: str, n: int, rng: random.Random) -> str:
    return "".join(rng.choices(chars, k=n))


def _mutations(value: str, positions: range) -> list[str]:
    out = []
    for i in positions:
        c = value[i]
        if c.isdigit():
            out.append(value[:i] + str((int(c) + 1) % 10) + value[i + 1 :])
    return out


# --- schemes with a verified check digit: synthetic numbers pass, every single-digit change fails


VERIFIED: list[tuple[str, Callable[[random.Random], str], Validator, Callable[[str], bool]]] = [
    ("CN-USCC", synth.uscc, validate_uscc, std_uscc.is_valid),
    ("JP-CN", synth.jp_corporate, validate_corporate_number, std_jp.is_valid),
    ("ZA-ITR", lambda r: synth.luhn10(r, "01239"), validate_income_tax_reference, std_za.is_valid),
    ("MA-ICE", synth.ice, validate_ice, std_ice.is_valid),
]


@pytest.mark.parametrize(
    ("name", "gen", "validate", "oracle"), VERIFIED, ids=[v[0] for v in VERIFIED]
)
def test_verified_schemes(
    name: str,
    gen: Callable[[random.Random], str],
    validate: Validator,
    oracle: Callable[[str], bool],
) -> None:
    caught = total = 0
    for value in synth.many(gen, seed=len(name), n=150):
        r = validate(value)
        assert r.ok, (value, r.message)
        assert not r.warnings
        assert oracle(value), value
        assert validate(f" {value[:4]}-{value[4:]} ".lower()).value == value
        mutated = _mutations(value, range(len(value)))
        total += len(mutated)
        for bad in mutated:
            verdict = validate(bad).ok
            # verdicts on corrupted numbers match the independent implementation exactly
            assert verdict == oracle(bad), bad
            caught += not verdict
    # mod 9/10/11/31/97 schemes catch most (not all) single-digit errors
    assert caught >= 0.7 * total


# --- schemes whose check digit is only a warning (UNOFFICIAL); last field = check position


def _rfc_oracle(v: str) -> bool:
    return std_rfc.is_valid(v, validate_check_digits=True)


UNOFFICIAL: list[
    tuple[str, Callable[[random.Random], str], Validator, Callable[[str], bool], int]
] = [
    ("CA-BN", synth.bn9, validate_bn, std_bn.is_valid, 8),
    ("MX-RFC-company", synth.rfc, validate_rfc, _rfc_oracle, -1),
    ("MX-RFC-person", lambda r: synth.rfc(r, individual=True), validate_rfc, _rfc_oracle, -1),
    ("VN-MST", synth.mst, validate_mst, std_mst.is_valid, 9),
    ("ID-NPWP", synth.npwp15, validate_npwp, std_npwp.is_valid, 8),
    ("KR-BRN", synth.kr_brn, validate_brn, std_brn.is_valid, 9),
    ("ZA-VAT", lambda r: synth.luhn10(r, "4"), validate_za_vat, lambda v: True, 9),
    # #174: the TH algorithm is not published by the RD or DBD; a mismatch warns
    ("TH-TIN", synth.th_tin, validate_tin, std_th.is_valid, 12),
]


@pytest.mark.parametrize(
    ("name", "gen", "validate", "oracle", "check_at"), UNOFFICIAL, ids=[u[0] for u in UNOFFICIAL]
)
def test_unofficial_checksums_warn_but_pass(
    name: str,
    gen: Callable[[random.Random], str],
    validate: Validator,
    oracle: Callable[[str], bool],
    check_at: int,
) -> None:
    warned = 0
    for value in synth.many(gen, seed=len(name) + 1, n=120):
        r = validate(value)
        assert r.ok, (value, r.message)
        assert not r.warnings
        assert oracle(value), value
        i = check_at % len(value)
        c = value[i]
        bad = value[:i] + (str((int(c) + 1) % 10) if c.isdigit() else "0") + value[i + 1 :]
        rb = validate(bad)
        assert rb.ok, bad  # never blocks
        assert rb.warnings, bad
        assert rb.warnings[0].code is ValidationCode.TAX_ID_CHECKSUM
        warned += 1
    assert warned == 120


def test_check_character_functions_match_oracle() -> None:
    rng = random.Random(99)
    for _ in range(500):
        p = _rand(L, rng.choice([3, 4]), rng) + _rand(D, 6, rng) + _rand(D + L, 2, rng)
        assert rfc_check_char(p) == std_rfc.calc_check_digit(p)
        u = rng.choice("159") + rng.choice("123") + _rand(D, 6, rng) + _rand(USCC_ALPHABET, 9, rng)
        assert uscc_check_char(u) == std_uscc.calc_check_digit(u)
        base = _rand(D, 12, rng)
        assert str(corporate_number_check_digit(base)) == std_jp.calc_check_digit(base)


# --- US EIN


def test_ein_prefixes_match_irs_table() -> None:
    invalid = {
        "00",
        "07",
        "08",
        "09",
        "17",
        "18",
        "19",
        "28",
        "29",
        "49",
        "69",
        "70",
        "78",
        "79",
        "89",
        "96",
        "97",
    }
    assert {f"{n:02d}" for n in range(100)} - invalid == VALID_EIN_PREFIXES


@pytest.mark.parametrize("prefix", sorted(VALID_EIN_PREFIXES))
def test_valid_ein_prefixes(prefix: str) -> None:
    v = prefix + "1234567"
    assert validate_ein(f"{prefix}-1234567").value == v
    assert std_ein.is_valid(v)
    assert format_ein(v) == f"{prefix}-1234567"


@pytest.mark.parametrize(
    "prefix",
    [
        "00",
        "07",
        "08",
        "09",
        "17",
        "18",
        "19",
        "28",
        "29",
        "49",
        "69",
        "70",
        "78",
        "79",
        "89",
        "96",
        "97",
    ],
)
def test_invalid_ein_prefixes(prefix: str) -> None:
    r = validate_ein(prefix + "1234567")
    assert r.code is ValidationCode.TAX_ID_PREFIX
    assert not std_ein.is_valid(prefix + "1234567")


@pytest.mark.parametrize("bad", ["", "12345678", "1234567890", "12-34567A8"])
def test_ein_format(bad: str) -> None:
    assert not validate_ein(bad).ok


# --- Canada BN15, Mexico specifics


def test_bn_program_account() -> None:
    bn = synth.bn9(random.Random(5))
    for program in ("RT", "RC", "RP", "RM", "RR", "RZ"):
        r = validate_bn(f"{bn} {program} 0001")
        assert r.ok
        assert not r.warnings
        assert r.value == f"{bn}{program}0001"
    assert validate_bn(bn + "RT001").code is ValidationCode.TAX_ID_FORMAT


@pytest.mark.parametrize("generic", ["XAXX010101000", "xexx010101000"])
def test_generic_rfcs(generic: str) -> None:
    r = validate_rfc(generic)
    assert r.ok
    assert not r.warnings


@pytest.mark.parametrize(
    "bad", ["AB0101011A1", "ABCD9913011A1", "ABC990230AB1", "ABC0101011A12X", "AB1C010101AB1"]
)
def test_rfc_format_and_date(bad: str) -> None:
    assert validate_rfc(bad).code is ValidationCode.TAX_ID_FORMAT


def test_rfc_accepts_ampersand_and_enye() -> None:
    for body in ("A&B010101AB", "ÑAB010101AB", "AÑBC010101AB"):
        value = body + rfc_check_char(body)
        r = validate_rfc(value.lower())
        assert r.ok, value
        assert not r.warnings


# --- Vietnam / Indonesia specifics


def test_mst_branch_and_personal_id() -> None:
    base = synth.mst(random.Random(3))
    assert validate_mst(f"{base}-001").value == f"{base}001"
    assert validate_mst(f"{base}-000").code is ValidationCode.TAX_ID_FORMAT
    assert validate_mst("012345678901").ok  # 12-digit personal id (from 1 Jul 2025)
    assert validate_mst("12345").code is ValidationCode.TAX_ID_FORMAT


def test_mst_rejects_zero_serial() -> None:
    assert validate_mst("0100000000").code is ValidationCode.TAX_ID_FORMAT


def test_npwp_forms() -> None:
    legacy = synth.npwp15(random.Random(4))
    printed = f"{legacy[:2]}.{legacy[2:5]}.{legacy[5:8]}.{legacy[8]}-{legacy[9:12]}.{legacy[12:]}"
    assert validate_npwp(printed).value == legacy
    assert npwp16(legacy) == "0" + legacy
    r16 = validate_npwp(npwp16(legacy))
    assert r16.ok
    assert not r16.warnings
    assert std_npwp.is_valid(npwp16(legacy))
    assert npwp16("3171234567890123") == "3171234567890123"
    nik = validate_npwp("3171234567890123")  # NIK-based: no check digit
    assert nik.ok
    assert not nik.warnings
    assert validate_npwp("1234").code is ValidationCode.TAX_ID_FORMAT


def test_korea_brn_office_code() -> None:
    for raw in ("100-01-00010", "101-00-00010", "101-01-00000"):
        r = validate_brn(raw)
        assert r.ok, raw
        prefix = [w for w in r.warnings if w.code is ValidationCode.TAX_ID_PREFIX]
        assert len(prefix) == 1, raw


def test_thailand_first_digit() -> None:
    assert validate_tin("9" + "0" * 12).code is ValidationCode.TAX_ID_FORMAT


# --- format-only schemes


FORMAT_ONLY: list[tuple[Validator, list[str], list[str]]] = [
    (
        validate_trn,
        ["100123456700003", "١٠٠١٢٣٤٥٦٧٠٠٠٠٣"],
        ["10012345670000", "1001234567000031", "10012345670000A"],
    ),
    (
        validate_bin,
        ["000123456-0101", "123456789", "0001234560101"],
        ["12345678", "12345678901", "00012345601011"],
    ),
    (validate_etin, ["123456789012"], ["12345678901", "1234567890123"]),
    (validate_pin, ["A123456789Z", "p000000001q"], ["B123456789Z", "A12345678Z", "A1234567890"]),
    (
        validate_ng_tax_id,
        ["12345678-0001", "1234567890", "12345678901", "1234567890123"],
        ["123456789", "12345678901234", "1234567A-0001"],
    ),
    (validate_tax_registration_number, ["123-456-789", "٣٤٥٦٧٨٩١٢"], ["12345678", "1234567890"]),
]


@pytest.mark.parametrize(("validate", "good", "bad"), FORMAT_ONLY)
def test_format_only_schemes(validate: Validator, good: list[str], bad: list[str]) -> None:
    for g in good:
        r = validate(g)
        assert r.ok, g
        assert not r.warnings
    for b in bad:
        assert validate(b).code is ValidationCode.TAX_ID_FORMAT, b


def test_format_only_agree_with_oracle() -> None:
    rng = random.Random(11)
    for _ in range(300):
        ke = rng.choice("AP") + _rand(D, 9, rng) + _rand(L, 1, rng)
        assert validate_pin(ke).ok == std_ke.is_valid(ke)
        eg = _rand(D, 9, rng)
        assert validate_tax_registration_number(eg).ok == std_eg.is_valid(eg)


# --- every pack dispatches its tax ids


@pytest.mark.parametrize(
    ("country", "tax_id", "gen"),
    [
        ("US", "EIN", synth.ein),
        ("CA", "BN", synth.bn9),
        ("MX", "RFC", synth.rfc),
        ("CN", "USCC", synth.uscc),
        ("VN", "MST", synth.mst),
        ("ID", "NPWP", synth.npwp15),
        ("TH", "TIN", synth.th_tin),
        ("KR", "BRN", synth.kr_brn),
        ("JP", "CORPORATE_NUMBER", synth.jp_corporate),
        ("ZA", "INCOME_TAX", lambda r: synth.luhn10(r, "01239")),
        ("ZA", "VAT", lambda r: synth.luhn10(r, "4")),
        ("MA", "ICE", synth.ice),
    ],
)
def test_pack_dispatch(country: str, tax_id: str, gen: Callable[[random.Random], str]) -> None:
    value = gen(random.Random(country))
    r = get_pack(country).validate_tax_id(tax_id, value)
    assert r.ok, (value, r.message)
    assert not r.warnings
