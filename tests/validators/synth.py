"""Synthetic identifier generators for validator tests (never real identifiers)."""

from __future__ import annotations

import random
import string

from app.validators.container import container_check_digit


def container_numbers(seed: int, n: int, category: str = "U") -> list[str]:
    rng = random.Random(seed)
    out: list[str] = []
    while len(out) < n:
        owner = "".join(rng.choices(string.ascii_uppercase, k=3))
        serial = "".join(rng.choices(string.digits, k=6))
        first = f"{owner}{category}{serial}"
        out.append(first + str(container_check_digit(first)))
    return out


def mutate_digit(value: str, index: int) -> str:
    d = int(value[index])
    return value[:index] + str((d + 1) % 10) + value[index + 1 :]
