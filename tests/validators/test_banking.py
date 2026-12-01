"""IBAN and SWIFT/BIC."""

from __future__ import annotations

import random
import re
import string

import pytest
from stdnum import bic as std_bic
from stdnum import iban as std_iban

from app.validators.banking import (
    IBAN_LENGTHS,
    bic11,
    format_iban,
    iban_check_digits,
    normalize_iban,
    validate_bic,
    validate_iban,
)
from app.validators.codes import ValidationCode
from app.validators.data.iban_registry import IBAN_BBAN

RNG = random.Random(13616)
_CHARS = {
    "n": string.digits,
    "a": string.ascii_uppercase,
    "c": string.digits + string.ascii_uppercase,
}


def synthetic_iban(country: str, rng: random.Random = RNG) -> str:
    bban = "".join(
        "".join(rng.choices(_CHARS[kind], k=int(n)))
        for n, kind in re.findall(r"(\d+)!([nac])", IBAN_BBAN[country])
    )
    return country + iban_check_digits(country, bban) + bban


IBANS = [synthetic_iban(cc) for cc in sorted(IBAN_BBAN) for _ in range(3)]


@pytest.mark.parametrize("iban", IBANS)
def test_synthetic_ibans_validate_and_agree_with_oracle(iban: str) -> None:
    r = validate_iban(iban)
    assert r.ok, (iban, r.message)
    assert r.value == iban
    # National BBAN check digits (BE, ES, ME, NO, …) are not part of ISO 13616 and are not
    # checked here; compare with the oracle's ISO-only mode.
    assert std_iban.validate(iban, check_country=False) == iban


@pytest.mark.parametrize("iban", IBANS[::2])
def test_single_character_errors_are_caught(iban: str) -> None:
    for i in range(4, len(iban)):
        c = iban[i]
        repl = str((int(c) + 1) % 10) if c.isdigit() else ("A" if c != "A" else "B")
        bad = iban[:i] + repl + iban[i + 1 :]
        assert not validate_iban(bad).ok, bad


@pytest.mark.parametrize("iban", IBANS[:30])
def test_print_format_round_trip(iban: str) -> None:
    printed = format_iban(iban)
    assert all(len(g) == 4 for g in printed.split(" ")[:-1])
    assert validate_iban(printed).value == iban
    assert validate_iban("IBAN " + printed.lower()).value == iban


@pytest.mark.parametrize(
    ("country", "length"),
    [("DE", 22), ("GB", 22), ("FR", 27), ("AE", 23), ("SA", 24), ("NL", 18), ("NO", 15),
     ("MT", 31), ("EG", 29), ("BE", 16), ("ES", 24), ("IT", 27)],
)  # fmt: skip
def test_registry_lengths(country: str, length: int) -> None:
    assert IBAN_LENGTHS[country] == length


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("D", ValidationCode.IBAN_FORMAT),
        ("1E89370400440532013000", ValidationCode.IBAN_FORMAT),
        ("DEXX370400440532013000", ValidationCode.IBAN_FORMAT),
        ("DE89-3704-0044-0532-0130-0#", ValidationCode.IBAN_FORMAT),
        ("US12345678901234567890", ValidationCode.IBAN_COUNTRY),
        ("IN12345678901234567890", ValidationCode.IBAN_COUNTRY),
        ("DE8937040044053201300", ValidationCode.IBAN_LENGTH),
        ("DE893704004405320130000", ValidationCode.IBAN_LENGTH),
        ("DE89370400440532013A00", ValidationCode.IBAN_BBAN_FORMAT),
        ("DE00370400440532013000", ValidationCode.IBAN_CHECKSUM),
        ("DE88370400440532013000", ValidationCode.IBAN_CHECKSUM),
    ],
)
def test_invalid_ibans(raw: str, code: ValidationCode) -> None:
    assert validate_iban(raw).code is code


def test_length_message() -> None:
    r = validate_iban("DE8937040044053201300")
    assert r.message == "IBANs from DE have 22 characters; this one has 21."


def test_normalise_strips_prefix_and_separators() -> None:
    assert normalize_iban(" iban de89.3704 0044-0532 0130 00 ") == "DE89370400440532013000"


# --- BIC ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("QWERDEFF", "QWERDEFF"),
        ("qwerdeff500", "QWERDEFF500"),
        ("ZXCV INBB", "ZXCVINBB"),
        ("PLMK AEAD XXX", "PLMKAEADXXX"),
        ("B1CDUS33", "B1CDUS33"),  # ISO 9362:2014 allows digits in the institution code
        ("ABCDXKPR", "ABCDXKPR"),  # Kosovo: not ISO 3166 but used by SWIFT
    ],
)
def test_valid_bics(raw: str, expected: str) -> None:
    r = validate_bic(raw)
    assert r.ok
    assert r.value == expected
    assert not r.warnings


@pytest.mark.parametrize(
    "bic",
    [
        "".join(RNG.choices(string.ascii_uppercase, k=4)) + cc + "2X"
        for cc in ("DE", "IN", "AE", "US", "JP", "MA")
    ],
)
def test_bic_agrees_with_oracle(bic: str) -> None:
    assert validate_bic(bic).ok
    assert std_bic.is_valid(bic)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("QWERDEF", ValidationCode.BIC_FORMAT),
        ("QWERDEFF5", ValidationCode.BIC_FORMAT),
        ("QWERDEFF5000", ValidationCode.BIC_FORMAT),
        ("QWER12FF", ValidationCode.BIC_FORMAT),
        ("QWERDE#F", ValidationCode.BIC_FORMAT),
        ("QWERQQFF", ValidationCode.BIC_COUNTRY),
        ("QWERUKFF", ValidationCode.BIC_COUNTRY),
    ],
)
def test_invalid_bics(raw: str, code: ValidationCode) -> None:
    assert validate_bic(raw).code is code


def test_bic_country_must_match_account() -> None:
    assert validate_bic("QWERDEFF", expected_country="de").ok
    r = validate_bic("QWERDEFF", expected_country="IN")
    assert r.code is ValidationCode.BIC_COUNTRY_MISMATCH
    assert r.message == "This SWIFT/BIC code is for DE, but the account is in IN."


def test_test_bic_warns() -> None:
    r = validate_bic("QWERDEF0")
    assert r.ok
    assert r.warnings[0].code is ValidationCode.BIC_TEST


def test_bic11() -> None:
    assert bic11("qwerdeff") == "QWERDEFFXXX"
    assert bic11("QWERDEFF500") == "QWERDEFF500"
