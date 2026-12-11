"""Synthetic tax-id generators: random bodies completed with each scheme's own check algorithm.

They never reproduce real identifiers on purpose; any collision with a real number is chance.
"""

from __future__ import annotations

import random
import string
from collections.abc import Callable

from app.packs.cn.pack import USCC_ALPHABET, uscc_check_char
from app.packs.in_.tax_ids import PAN_HOLDER_TYPES
from app.packs.jp.pack import corporate_number_check_digit
from app.packs.kr.identity import brn_check_digit, crn_check_digit
from app.packs.ma.pack import ice_check_digits
from app.packs.mx.pack import rfc_check_char
from app.packs.th.pack import tin_check_digit
from app.packs.vn.pack import mst_check_digit_ok
from app.validators.checksums import ALNUM36, luhn_check_char

D, L = string.digits, string.ascii_uppercase


def _d(rng: random.Random, n: int) -> str:
    return "".join(rng.choices(D, k=n))


def _l(rng: random.Random, n: int) -> str:
    return "".join(rng.choices(L, k=n))


def pan(rng: random.Random) -> str:
    return (
        _l(rng, 3)
        + rng.choice(list(PAN_HOLDER_TYPES))
        + _l(rng, 1)
        + f"{rng.randint(1, 9999):04d}"
        + _l(rng, 1)
    )


def gstin(rng: random.Random, state: str | None = None) -> str:
    st = state or f"{rng.randint(1, 38):02d}"
    body = st + pan(rng) + rng.choice("123456789ABC") + "Z"
    return body + luhn_check_char(body, ALNUM36)


def ein(rng: random.Random) -> str:
    return rng.choice(["01", "12", "27", "45", "68", "77", "88", "95", "98"]) + _d(rng, 7)


def bn9(rng: random.Random) -> str:
    body = _d(rng, 8)
    return body + luhn_check_char(body)


def rfc(rng: random.Random, individual: bool = False) -> str:
    date = f"{rng.randint(0, 99):02d}{rng.randint(1, 12):02d}{rng.randint(1, 28):02d}"
    body = (
        _l(rng, 4 if individual else 3)
        + date
        + rng.choice("123456789ABCDEFGHIJKLMNPQRSTUV")
        + rng.choice("123456789ABCDEFGHIJKLMNPQRSTUVWXYZ")
    )
    return body + rfc_check_char(body)


def uscc(rng: random.Random) -> str:
    body = (
        rng.choice("159")
        + rng.choice("123")
        + _d(rng, 6)
        + "".join(rng.choices(USCC_ALPHABET, k=9))
    )
    return body + uscc_check_char(body)


def mst(rng: random.Random) -> str:
    while True:
        cand = f"{rng.randint(1, 99):02d}" + _d(rng, 8)
        if cand[2:9] != "0000000" and mst_check_digit_ok(cand):
            return cand


def npwp15(rng: random.Random) -> str:
    head = _d(rng, 8)
    return head + luhn_check_char(head) + _d(rng, 6)


def th_tin(rng: random.Random) -> str:
    body = rng.choice("012345678") + _d(rng, 11)
    return body + str(tin_check_digit(body))


def kr_brn(rng: random.Random) -> str:
    body = str(rng.randint(101, 999)) + f"{rng.randint(1, 99):02d}" + f"{rng.randint(1, 9999):04d}"
    return body + str(brn_check_digit(body))


def kr_crn(rng: random.Random) -> str:
    body = _d(rng, 12)
    return body + str(crn_check_digit(body))


def jp_corporate(rng: random.Random) -> str:
    base = _d(rng, 12)
    check = corporate_number_check_digit(base)
    return str(check) + base


def luhn10(rng: random.Random, first: str) -> str:
    body = rng.choice(first) + _d(rng, 8)
    return body + luhn_check_char(body)


def ice(rng: random.Random) -> str:
    first = _d(rng, 13)
    return first + ice_check_digits(first)


def many(gen: Callable[[random.Random], str], seed: int, n: int) -> list[str]:
    rng = random.Random(seed)
    return [gen(rng) for _ in range(n)]


# Taiwan UBN, written out as in the FIA notice (an independent check of the pack's rule).
TW_UBN_WEIGHTS = (1, 2, 1, 2, 1, 2, 4, 1)


def tw_ubn_total(value: str, seventh: int | None = None) -> int:
    """The notice's Z: products written out, their digits added; `seventh` overrides the 7th
    digit's contribution (1 or 0 when the 7th digit is 7)."""
    total = 0
    for i, (d, w) in enumerate(zip(value, TW_UBN_WEIGHTS, strict=True)):
        product = int(d) * w
        if i == 6 and seventh is not None:
            total += seventh
        else:
            total += sum(int(c) for c in str(product))
    return total


def official_valid(value: str) -> bool:
    if value[6] == "7":
        return any(tw_ubn_total(value, s) % 5 == 0 for s in (1, 0))
    return tw_ubn_total(value) % 5 == 0


def tw_ubn(rng: random.Random, *, seventh: int | None = None) -> str:
    """A random valid UBN: seven random digits, then the last digit the official rule accepts."""
    while True:
        body = [rng.randint(0, 9) for _ in range(7)]
        if seventh is not None:
            body[6] = seventh
        elif body[6] == 7:
            continue
        head = "".join(map(str, body))
        for last in rng.sample(range(10), 10):
            if official_valid(head + str(last)):
                return head + str(last)


def tw_ubn_not_seven(rng: random.Random) -> str:
    return tw_ubn(rng)


def tw_ubn_with_seven(rng: random.Random) -> str:
    return tw_ubn(rng, seventh=7)
