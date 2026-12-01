"""Check-digit algorithms shared by validators and country packs.

Pure integer arithmetic; inputs are already-normalised strings. Each function documents the
standard it implements. Callers decide what a failure means (error or warning).
"""

from __future__ import annotations

from collections.abc import Sequence

DIGITS = "0123456789"
ALNUM36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def weighted_sum(digits: str, weights: Sequence[int]) -> int:
    """Sum of int(digit) * weight, pairing from the left. `digits` must be decimal digits."""
    return sum(int(d) * w for d, w in zip(digits, weights, strict=False))


def luhn_checksum(number: str, alphabet: str = DIGITS) -> int:
    """Luhn mod-N checksum over the whole string (including any check character).

    For N = 10 this is ISO/IEC 7812-1 (Luhn). A valid number has checksum 0. Characters are
    doubled from the second-rightmost; for mod N the doubled value is reduced as
    floor(p / N) + p mod N.
    """
    n = len(alphabet)
    total = 0
    for i, ch in enumerate(reversed(number)):
        v = alphabet.index(ch)
        if i % 2 == 1:
            v *= 2
            v = v // n + v % n
        total += v
    return total % n


def luhn_check_char(payload: str, alphabet: str = DIGITS) -> str:
    """The Luhn mod-N character to append to `payload`."""
    n = len(alphabet)
    return alphabet[(n - luhn_checksum(payload + alphabet[0], alphabet)) % n]


def luhn_valid(number: str, alphabet: str = DIGITS) -> bool:
    return (
        bool(number) and all(c in alphabet for c in number) and luhn_checksum(number, alphabet) == 0
    )


def alnum_to_int_string(text: str) -> str:
    """ISO 7064 / ISO 13616 letter expansion: 0-9 stay, A=10 … Z=35."""
    return "".join(str(ALNUM36.index(c)) for c in text)


def mod97(text: str) -> int:
    """Remainder mod 97 of the (letter-expanded) number. ISO 7064 MOD 97-10 is valid at 1."""
    return int(alnum_to_int_string(text)) % 97


def iso7064_mod11_10_check(payload: str) -> str:
    """ISO 7064 MOD 11,10 check digit (pure hybrid system), e.g. DE VAT, HR OIB."""
    product = 10
    for d in payload:
        s = (int(d) + product) % 10
        if s == 0:
            s = 10
        product = (2 * s) % 11
    return str((11 - product) % 10)
