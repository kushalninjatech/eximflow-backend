"""ISO 6346 container numbers: owner code (3 letters), category (U, J or Z), 6-digit serial and a
check digit. Small local helper; the shared validators package replaces it when it lands on main.
"""

from __future__ import annotations

import re

_SHAPE = re.compile(r"^[A-Z]{3}[UJZ][0-9]{7}$")


def _letter_values() -> dict[str, int]:
    # A=10, then +1 per letter, skipping multiples of 11 (11, 22, 33).
    values: dict[str, int] = {}
    n = 10
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if n % 11 == 0:
            n += 1
        values[letter] = n
        n += 1
    return values


_LETTERS = _letter_values()


def normalise(number: str) -> str:
    """Upper-case and drop spaces, dashes and slashes people type between the parts."""
    return re.sub(r"[\s\-/]", "", number).upper()


def check_digit(first_ten: str) -> int:
    """The check digit for the owner code, category and serial (10 characters)."""
    if len(first_ten) != 10:
        raise ValueError("need the first 10 characters")
    total = 0
    for i, ch in enumerate(first_ten):
        value = _LETTERS[ch] if ch.isalpha() else int(ch)
        total += value * (2**i)
    return total % 11 % 10


def is_valid(number: str) -> bool:
    n = normalise(number)
    if not _SHAPE.match(n):
        return False
    return check_digit(n[:10]) == int(n[10])
