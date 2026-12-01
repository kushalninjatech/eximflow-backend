"""EU VAT numbers per member state, EORI, and member-state pack overrides.

Differential tests: random candidates in each member state's shape are judged by our validator and
by python-stdnum (independent implementation of the national algorithms); verdicts must agree,
except where we deliberately check format only (see app/packs/eu/vat.py).
"""

from __future__ import annotations

import random
import string
from collections.abc import Callable

import pytest
from stdnum.eu import vat as std_vat

from app.packs.eu.vat import (
    EORI_COUNTRIES,
    MEMBER_STATES,
    VAT_RULES,
    validate_eori,
    validate_vat,
    vat_prefix,
)
from app.packs.registry import get_pack
from app.validators.codes import ValidationCode

D, L = string.digits, string.ascii_uppercase
NZ = "123456789"


def _g(*parts: str | Callable[[random.Random], str]) -> Callable[[random.Random], str]:
    def gen(rng: random.Random) -> str:
        out = []
        for p in parts:
            out.append(p(rng) if callable(p) else p)
        return "".join(out)

    return gen


def d(n: int) -> Callable[[random.Random], str]:
    return lambda rng: "".join(rng.choices(D, k=n))


def one(chars: str) -> Callable[[random.Random], str]:
    return lambda rng: rng.choice(chars)


# (prefix, candidate generator, strict) — strict means verdicts must be identical.
SHAPES: list[tuple[str, Callable[[random.Random], str], bool]] = [
    ("AT", _g("U", d(8)), True),
    ("BE", _g(one("01"), d(9)), True),
    ("BG", _g(d(9)), True),
    ("BG", _g(d(10)), False),
    ("CY", _g(d(8), one(L)), True),
    ("CZ", _g(one("012345678"), d(7)), True),
    ("CZ", _g("6", d(8)), True),
    ("CZ", _g(d(10)), False),
    ("DE", _g(one(NZ), d(8)), True),
    ("DK", _g(one(NZ), d(7)), True),
    ("EE", _g(d(9)), True),
    ("EL", _g(d(9)), True),
    ("ES", _g(one("ABCDEFGHJNPQRSUVW"), d(7), one(D + "JABCDEFGHI")), True),
    ("ES", _g(d(8), one(L)), True),
    ("ES", _g(one("XYZ"), d(7), one(L)), True),
    ("ES", _g(one("KLM"), d(7), one(L)), True),
    ("FI", _g(d(8)), True),
    (
        "FR",
        _g(
            one("0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"),
            one("0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"),
            d(9),
        ),
        True,
    ),
    ("HR", _g(d(11)), True),
    ("HU", _g(d(8)), True),
    ("IE", _g(d(7), one("ABCDEFGHIJKLMNOPQRSTUVW")), True),
    ("IE", _g(d(7), one("ABCDEFGHIJKLMNOPQRSTUVW"), one("ABHW")), True),
    ("IE", _g(d(1), one(L + "+*"), d(5), one("ABCDEFGHIJKLMNOPQRSTUVW")), True),
    ("IT", _g(d(7), lambda r: f"{r.randint(1, 100):03d}", d(1)), True),
    ("LT", _g(d(7), "1", d(1)), True),
    ("LT", _g(d(10), "1", d(1)), True),
    ("LU", _g(d(8)), True),
    ("LV", _g(one("456789"), d(10)), True),
    ("LV", _g(one("0123"), d(10)), False),
    ("MT", _g(one(NZ), d(7)), True),
    ("NL", _g(d(9), "B", lambda r: f"{r.randint(1, 99):02d}"), True),
    ("PL", _g(d(10)), True),
    ("PT", _g(one(NZ), d(8)), True),
    ("RO", _g(one(NZ), lambda r: "".join(r.choices(D, k=r.randint(1, 9)))), True),
    ("SE", _g(d(10), "01"), True),
    ("SI", _g(one(NZ), d(7)), True),
    ("SK", _g(one(NZ), d(1), one("234789"), d(7)), False),
    ("XI", _g(one(NZ), d(8)), True),
    ("XI", _g(one(NZ), d(11)), True),
]


@pytest.mark.parametrize(
    ("prefix", "gen", "strict"), SHAPES, ids=[f"{p}-{i}" for i, (p, _, _) in enumerate(SHAPES)]
)
def test_vat_agrees_with_independent_implementation(
    prefix: str, gen: Callable[[random.Random], str], strict: bool
) -> None:
    rng = random.Random(f"{prefix}-{gen.__qualname__}-{strict}")
    n = 6000 if prefix in ("FR", "BE", "LU") else 1500
    valid = 0
    for _ in range(n):
        cand = prefix + gen(rng)
        ours = validate_vat(cand).ok
        theirs = std_vat.is_valid(cand)
        valid += ours
        if strict:
            assert ours == theirs, cand
        elif theirs:
            assert ours, cand  # never reject what the national algorithm accepts
    assert valid >= 10, "generator should hit valid numbers"


def _valid_samples(prefix: str, gen: Callable[[random.Random], str], k: int) -> list[str]:
    rng = random.Random(7)
    out: list[str] = []
    while len(out) < k:
        cand = prefix + gen(rng)
        if validate_vat(cand).ok and std_vat.is_valid(cand):
            out.append(cand)
    return out


SAMPLES = [s for prefix, gen, strict in SHAPES if strict for s in _valid_samples(prefix, gen, 3)]


@pytest.mark.parametrize("value", SAMPLES)
def test_vat_normalisation_and_member_state(value: str) -> None:
    prefix = value[:2]
    member = "GR" if prefix == "EL" else prefix
    spaced = f" {value[:2].lower()} {value[2:5]}.{value[5:]} "
    assert validate_vat(spaced).value == value
    # bare number with the member state given
    assert validate_vat(value[2:], member_state=member).value == value
    # prefixed number with the member state given
    assert validate_vat(value, member_state=member.lower()).value == value
    # the member-state pack validates it too
    assert get_pack(member).validate_tax_id("VAT", value).ok


@pytest.mark.parametrize("value", SAMPLES[::4])
def test_vat_wrong_member_state(value: str) -> None:
    other = "DE" if value[:2] != "DE" else "FR"
    assert not validate_vat(value, member_state=other).ok


def test_greece_accepts_gr_prefix_and_returns_el() -> None:
    el = next(s for s in SAMPLES if s.startswith("EL"))
    assert validate_vat("GR" + el[2:]).value == el
    assert validate_vat("GR" + el[2:], member_state="GR").value == el


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("123456789", ValidationCode.TAX_ID_FORMAT),
        ("US123456789", ValidationCode.TAX_ID_FORMAT),
        ("GB123456789", ValidationCode.TAX_ID_FORMAT),
        ("DE12345678", ValidationCode.TAX_ID_FORMAT),
        ("DE012345678", ValidationCode.TAX_ID_FORMAT),
        ("ATX12345678", ValidationCode.TAX_ID_FORMAT),
        ("NL123456789C01", ValidationCode.TAX_ID_FORMAT),
        ("NL000000000B01", ValidationCode.TAX_ID_CHECKSUM),
        ("IT0000000000001", ValidationCode.TAX_ID_FORMAT),
        ("IT00000000001", ValidationCode.TAX_ID_CHECKSUM),
        ("CY12000000A", ValidationCode.TAX_ID_CHECKSUM),
        ("ESI1234567A", ValidationCode.TAX_ID_CHECKSUM),
        ("FRIO123456789", ValidationCode.TAX_ID_FORMAT),
    ],
)
def test_vat_invalid(raw: str, code: ValidationCode) -> None:
    assert validate_vat(raw).code is code


@pytest.mark.parametrize("value", ["XIGD123", "XIGD499", "XIHA500", "XIHA999"])
def test_northern_ireland_government_numbers(value: str) -> None:
    assert validate_vat(value).value == value
    assert std_vat.is_valid(value)


@pytest.mark.parametrize("value", ["XIGD500", "XIHA499"])
def test_northern_ireland_government_number_ranges(value: str) -> None:
    assert validate_vat(value).code is ValidationCode.TAX_ID_FORMAT


def test_czech_legal_entities_never_start_with_9() -> None:
    assert validate_vat("CZ91234567").code is ValidationCode.TAX_ID_CHECKSUM
    assert not std_vat.is_valid("CZ91234567")


def test_vat_message_names_the_country() -> None:
    r = validate_vat("DE12345678")
    assert r.message == "This DE VAT number is not in the expected format (DE + 9 digits)."


def test_vat_rules_cover_every_member_state_and_xi() -> None:
    assert {vat_prefix(m) for m in MEMBER_STATES} | {"XI"} == set(VAT_RULES)
    assert len(MEMBER_STATES) == 27


@pytest.mark.parametrize("member", sorted(MEMBER_STATES))
def test_member_pack_vat_validator_is_specialised(member: str) -> None:
    pack = get_pack(member)
    assert pack.tax_id_type("VAT") is not None
    assert pack.tax_id_type("VAT").hint == VAT_RULES[vat_prefix(member)].hint  # type: ignore[union-attr]
    other = "IT00000000001" if member != "IT" else "DE000000000"
    assert not pack.validate_tax_id("VAT", other).ok


def test_unknown_member_state_is_a_format_error() -> None:
    assert validate_vat("123", member_state="US").code is ValidationCode.TAX_ID_FORMAT


# --- EORI ------------------------------------------------------------------------------------


def _eori(rng: random.Random, country: str) -> str:
    return country + "".join(rng.choices(D + L, k=rng.randint(1, 15)))


@pytest.mark.parametrize("country", sorted(EORI_COUNTRIES))
def test_eori_valid(country: str) -> None:
    rng = random.Random(country)
    for _ in range(10):
        v = _eori(rng, country)
        assert validate_eori(v.lower()).value == v
        assert validate_eori(v, member_state=country).ok
        assert get_pack(country).validate_tax_id("EORI", v).ok


@pytest.mark.parametrize(
    ("raw", "member", "code"),
    [
        ("", None, ValidationCode.REQUIRED),
        ("DE", None, ValidationCode.TAX_ID_FORMAT),
        ("DE1234567890123456", None, ValidationCode.TAX_ID_FORMAT),
        ("12345", None, ValidationCode.TAX_ID_FORMAT),
        ("GB123456789000", None, ValidationCode.TAX_ID_PREFIX),
        ("EL123456789", None, ValidationCode.TAX_ID_PREFIX),
        ("US123", None, ValidationCode.TAX_ID_PREFIX),
        ("FR12345678901234", "DE", ValidationCode.TAX_ID_PREFIX),
    ],
)
def test_eori_invalid(raw: str, member: str | None, code: ValidationCode) -> None:
    assert validate_eori(raw, member_state=member).code is code
