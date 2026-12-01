"""EU VAT identification numbers (per member state) and EORI numbers.

Formats follow the European Commission's VIES number structures; check-digit algorithms are the
national ones, cross-checked in tests against python-stdnum (ADR 0011). Where the number can be a
personal identifier (BG 10 digits, CZ 9-10 digits, LV starting 0-3, SK birth numbers) only the
format is checked here: personal-number checksums need date logic and a false rejection would
block a real trader, which is worse than a missed typo that VIES will catch.

EORI (Regulation (EU) No 952/2013, Delegated Reg. 2015/2446 art. 1(18)): ISO country code + up
to 15 alphanumeric characters. No EU-wide check digit; existence is checked with the
Commission's EORI validation service, not here. Northern Ireland uses XI for both.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from app.packs.base import check_tax_id, normalize_tax_id
from app.validators.checksums import (
    iso7064_mod11_10_check,
    luhn_check_char,
    luhn_checksum,
    luhn_valid,
    mod97,
    weighted_sum,
)
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed

# ISO alpha-2 -> VAT prefix (Greece is EL in VAT, GR in ISO and EORI).
MEMBER_STATES: Final[dict[str, str]] = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "CY": "Cyprus",
    "CZ": "Czechia",
    "DE": "Germany",
    "DK": "Denmark",
    "EE": "Estonia",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "GR": "Greece",
    "HR": "Croatia",
    "HU": "Hungary",
    "IE": "Ireland",
    "IT": "Italy",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "LV": "Latvia",
    "MT": "Malta",
    "NL": "Netherlands",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SE": "Sweden",
    "SI": "Slovenia",
    "SK": "Slovakia",
}
NON_EURO_CURRENCIES: Final[dict[str, str]] = {
    "CZ": "CZK",
    "DK": "DKK",
    "HU": "HUF",
    "PL": "PLN",
    "RO": "RON",
    "SE": "SEK",
}


def vat_prefix(iso2: str) -> str:
    return "EL" if iso2 == "GR" else iso2


def _d(s: str) -> list[int]:
    return [int(c) for c in s]


# --- national check digits (input: the number without the country prefix) -------------------


def _at(n: str) -> bool:
    return str((6 - luhn_checksum(n[1:8])) % 10) == n[8]


def _be(n: str) -> bool:
    return (int(n[:-2]) + int(n[-2:])) % 97 == 0


def _bg(n: str) -> bool:
    if len(n) == 10:
        return True  # personal / foreigner numbers: format only (see module docstring)
    check = sum((i + 1) * d for i, d in enumerate(_d(n[:8]))) % 11
    if check == 10:
        check = sum((i + 3) * d for i, d in enumerate(_d(n[:8]))) % 11
    return check % 10 == int(n[8])


_CY_ODD: Final = {
    "0": 1,
    "1": 0,
    "2": 5,
    "3": 7,
    "4": 9,
    "5": 13,
    "6": 15,
    "7": 17,
    "8": 19,
    "9": 21,
}


def _cy(n: str) -> bool:
    if n.startswith("12"):
        return False
    total = sum(_CY_ODD[c] for c in n[0:8:2]) + sum(int(c) for c in n[1:8:2])
    return "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[total % 26] == n[8]


def _cz(n: str) -> bool:
    if len(n) == 8:
        if n[0] == "9":
            return False
        check = (11 - sum((8 - i) * d for i, d in enumerate(_d(n[:7])))) % 11
        return (check or 1) % 10 == int(n[7])
    if len(n) == 9 and n[0] == "6":
        check = sum((8 - i) * d for i, d in enumerate(_d(n[1:8]))) % 11
        return (8 - (10 - check) % 11) % 10 == int(n[8])
    return True  # 9-10 digit personal numbers: format only


def _de(n: str) -> bool:
    return iso7064_mod11_10_check(n[:8]) == n[8]


def _dk(n: str) -> bool:
    return weighted_sum(n, (2, 7, 6, 5, 4, 3, 2, 1)) % 11 == 0


def _ee(n: str) -> bool:
    return weighted_sum(n, (3, 7, 1, 3, 7, 1, 3, 7, 1)) % 10 == 0


def _el(n: str) -> bool:
    c = 0
    for d in _d(n[:8]):
        c = c * 2 + d
    return c * 2 % 11 % 10 == int(n[8])


_DNI_LETTERS: Final = "TRWAGMYFPDXBNJZSQVHLCKE"


def _es(n: str) -> bool:
    first, body, last = n[0], n[1:8], n[8]
    if first.isdigit():  # DNI (natural persons)
        return _DNI_LETTERS[int(n[:8]) % 23] == last
    if first in "XYZ":  # NIE (foreigners)
        return _DNI_LETTERS[int(str("XYZ".index(first)) + body) % 23] == last
    if first in "KLM":  # special natural persons
        return _DNI_LETTERS[int(body) % 23] == last
    if first in "ABCDEFGHJNPQRSUVW":  # CIF (legal entities)
        digit = luhn_check_char(body)
        return last in (digit, "JABCDEFGHI"[int(digit)])
    return False


def _fi(n: str) -> bool:
    return weighted_sum(n, (7, 9, 10, 5, 8, 4, 2, 1)) % 11 == 0


_FR_ALPHABET: Final = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def _fr(n: str) -> bool:
    key, siren = n[:2], n[2:]
    if siren[:3] != "000" and not luhn_valid(siren):
        return False
    if key.isdigit():
        return int(key) == int(siren + "12") % 97
    a, b = _FR_ALPHABET.index(key[0]), _FR_ALPHABET.index(key[1])
    check = a * 24 + b - 10 if key[0].isdigit() else a * 34 + b - 100
    return (int(siren) + 1 + check // 11) % 11 == check % 11


def _hr(n: str) -> bool:
    return iso7064_mod11_10_check(n[:10]) == n[10]


def _hu(n: str) -> bool:
    return weighted_sum(n, (9, 7, 3, 1, 9, 7, 3, 1)) % 10 == 0


_IE_ALPHABET: Final = "WABCDEFGHIJKLMNOPQRSTUV"


def _ie_check(digits7: str, extra: str) -> str:
    total = sum((8 - i) * d for i, d in enumerate(_d(digits7))) + 9 * _IE_ALPHABET.index(extra)
    return _IE_ALPHABET[total % 23]


def _ie(n: str) -> bool:
    if n[:7].isdigit():  # new style 1234567T or 1234567TW
        return _ie_check(n[:7], n[8:] or "W") == n[7]
    # old style: digit, letter/+/*, 5 digits, check letter
    return _ie_check(("0" + n[2:7] + n[0]), "W") == n[7]


def _it(n: str) -> bool:
    office = n[7:10]
    if int(n[:7]) == 0 or not ("001" <= office <= "100" or office in ("120", "121", "888", "999")):
        return False
    return luhn_valid(n)


def _lt_check(n: str) -> int:
    check = sum((1 + i % 9) * d for i, d in enumerate(_d(n))) % 11
    if check == 10:
        check = sum((1 + (i + 2) % 9) * d for i, d in enumerate(_d(n)))
    return check % 11 % 10


def _lt(n: str) -> bool:
    marker = n[7] if len(n) == 9 else n[10]
    return marker == "1" and _lt_check(n[:-1]) == int(n[-1])


def _lu(n: str) -> bool:
    return int(n[:6]) % 89 == int(n[6:])


def _lv(n: str) -> bool:
    if n[0] > "3":  # legal entities
        return weighted_sum(n, (9, 1, 4, 8, 3, 10, 2, 5, 7, 6, 1)) % 11 == 3
    return True  # personal codes: format only


def _mt(n: str) -> bool:
    return weighted_sum(n, (3, 4, 6, 7, 8, 9, 10, 1)) % 37 == 0


def _nl(n: str) -> bool:
    if int(n[:9]) == 0 or int(n[10:]) == 0:
        return False
    bsn = (sum((9 - i) * d for i, d in enumerate(_d(n[:8]))) - int(n[8])) % 11 == 0
    return bsn or mod97("NL" + n) == 1


def _pl(n: str) -> bool:
    return weighted_sum(n, (6, 5, 7, 2, 3, 4, 5, 6, 7, -1)) % 11 == 0


def _pt(n: str) -> bool:
    s = sum((9 - i) * d for i, d in enumerate(_d(n[:8])))
    return (11 - s) % 11 % 10 == int(n[8])


def _ro(n: str) -> bool:
    body = n[:-1].zfill(9)
    check = 10 * weighted_sum(body, (7, 5, 3, 2, 1, 7, 5, 3, 2))
    return check % 11 % 10 == int(n[-1])


def _se(n: str) -> bool:
    return luhn_valid(n[:10])


def _si(n: str) -> bool:
    check = 11 - sum((8 - i) * d for i, d in enumerate(_d(n[:7]))) % 11
    return (0 if check == 10 else check) == int(n[7])


def _sk(n: str) -> bool:
    # Legal entities and birth numbers are both divisible by 11; birth numbers whose remainder
    # was 10 carry check digit 0.
    return int(n) % 11 == 0 or (int(n[:9]) % 11 == 10 and n[9] == "0")


def _xi(n: str) -> bool:
    if n[:2] in ("GD", "HA"):
        return True  # government departments / health authorities: format only
    total = weighted_sum(n[:9], (8, 7, 6, 5, 4, 3, 2, 10, 1)) % 97
    return total in (0, 42, 55) if int(n[:3]) >= 100 else total == 0


@dataclass(frozen=True, slots=True)
class VatRule:
    prefix: str
    pattern: re.Pattern[str]
    checksum: Callable[[str], bool]
    hint: str


def _rule(prefix: str, pattern: str, checksum: Callable[[str], bool], hint: str) -> VatRule:
    return VatRule(prefix, re.compile(pattern), checksum, hint)


VAT_RULES: Final[dict[str, VatRule]] = {
    r.prefix: r
    for r in (
        _rule("AT", r"U\d{8}", _at, "ATU + 8 digits"),
        _rule("BE", r"[01]\d{9}", _be, "BE + 10 digits starting 0 or 1"),
        _rule("BG", r"\d{9,10}", _bg, "BG + 9 or 10 digits"),
        _rule("CY", r"\d{8}[A-Z]", _cy, "CY + 8 digits + 1 letter"),
        _rule("CZ", r"\d{8,10}", _cz, "CZ + 8 to 10 digits"),
        _rule("DE", r"[1-9]\d{8}", _de, "DE + 9 digits"),
        _rule("DK", r"[1-9]\d{7}", _dk, "DK + 8 digits"),
        _rule("EE", r"\d{9}", _ee, "EE + 9 digits"),
        _rule("EL", r"\d{9}", _el, "EL + 9 digits"),
        _rule("ES", r"[0-9A-Z]\d{7}[0-9A-Z]", _es, "ES + 9 characters"),
        _rule("FI", r"\d{8}", _fi, "FI + 8 digits"),
        _rule("FR", r"[0-9A-HJ-NP-Z]{2}\d{9}", _fr, "FR + 2-character key + 9-digit SIREN"),
        _rule("HR", r"\d{11}", _hr, "HR + 11 digits"),
        _rule("HU", r"\d{8}", _hu, "HU + 8 digits"),
        _rule("IE", r"\d{7}[A-W][A-IW]?|\d[A-Z+*]\d{5}[A-W]", _ie, "IE + 8 or 9 characters"),
        _rule("IT", r"\d{11}", _it, "IT + 11 digits"),
        _rule("LT", r"\d{9}|\d{12}", _lt, "LT + 9 or 12 digits"),
        _rule("LU", r"\d{8}", _lu, "LU + 8 digits"),
        _rule("LV", r"\d{11}", _lv, "LV + 11 digits"),
        _rule("MT", r"[1-9]\d{7}", _mt, "MT + 8 digits"),
        _rule("NL", r"\d{9}B\d{2}", _nl, "NL + 9 digits + B + 2 digits"),
        _rule("PL", r"\d{10}", _pl, "PL + 10 digits"),
        _rule("PT", r"[1-9]\d{8}", _pt, "PT + 9 digits"),
        _rule("RO", r"[1-9]\d{1,9}", _ro, "RO + 2 to 10 digits"),
        _rule("SE", r"\d{10}01", _se, "SE + 12 digits ending 01"),
        _rule("SI", r"[1-9]\d{7}", _si, "SI + 8 digits"),
        _rule("SK", r"\d{10}", _sk, "SK + 10 digits"),
        _rule("XI", r"\d{9}|\d{12}|GD[0-4]\d{2}|HA[5-9]\d{2}", _xi, "XI + 9 or 12 digits"),
    )
}


def _split(value: str, member_state: str | None) -> tuple[str | None, str]:
    """('DE', '123…') from 'DE123…' or, with a member state, from the bare number."""
    if member_state is not None:
        prefix = vat_prefix(member_state)
        if prefix not in VAT_RULES:
            return None, value
        for p in {prefix, member_state}:
            if value.startswith(p) and VAT_RULES[prefix].pattern.fullmatch(value[len(p) :]):
                return prefix, value[len(p) :]
        return prefix, value
    head = value[:2]
    if head == "GR":
        head = "EL"
    return (head, value[2:]) if head in VAT_RULES else (None, value)


def validate_vat(raw: str, member_state: str | None = None) -> Result[str]:
    """Validate an EU VAT number. Returns it with its VIES prefix (e.g. 'DE…', 'EL…').

    With `member_state` (ISO alpha-2, or 'XI'), the prefix may be omitted but must match if given.
    """
    value = normalize_tax_id(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field="VAT number")
    prefix, number = _split(value, member_state.upper() if member_state else None)
    if prefix is None:
        return failed(
            ValidationCode.TAX_ID_FORMAT, name="VAT number", hint="country prefix + number"
        )
    return _check(VAT_RULES[prefix], number)


def _check(rule: VatRule, number: str) -> Result[str]:
    result = check_tax_id(
        number,
        name=f"{rule.prefix} VAT number",
        hint=rule.hint,
        pattern=rule.pattern,
        checksum=rule.checksum,
    )
    if result.value is None:
        return result
    return Result(value=rule.prefix + result.value, issues=result.issues)


EORI_RE: Final = re.compile(r"[A-Z]{2}[0-9A-Z]{1,15}")
EORI_COUNTRIES: Final[frozenset[str]] = frozenset({*MEMBER_STATES, "XI"})


def validate_eori(raw: str, member_state: str | None = None) -> Result[str]:
    """EORI: EU country code (ISO, so Greece is GR) or XI + up to 15 letters/digits."""
    expected = member_state.upper() if member_state else None
    return check_tax_id(
        raw,
        name="EORI number",
        hint="country code + up to 15 letters or digits",
        pattern=EORI_RE,
        bad_prefix=lambda v: (
            v[:2]
            if v[:2] not in EORI_COUNTRIES or (expected is not None and v[:2] != expected)
            else None
        ),
    )
