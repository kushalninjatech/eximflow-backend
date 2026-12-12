"""The home countries the 13-step acceptance test runs for: one module per country
(`<cc>.py`, `in_.py` where the code is a Python keyword), each defining one public `PackCase`.

`discover()` imports every module in this package and collects its case, sorted by code; a new
country adds only its own file. `CASES` is what the acceptance test parametrises over, narrowed
by `ACCEPTANCE_CASES=HK,IN` when set (an unknown code is an error, never an empty run).

A case may say a step is correctly not required in its country, or waits on a gap, with
`step_marks` (`not_required(reason)`, `xfail(gap_id)`; see `acceptance/marks.py` and the README).
"""

from __future__ import annotations

import importlib
import os
import pkgutil
from collections.abc import Mapping
from types import ModuleType

from tests.integration.e2e.acceptance.case import PackCase

ENV = "ACCEPTANCE_CASES"


def _case_of(module: ModuleType) -> PackCase:
    found = [
        value
        for name, value in vars(module).items()
        if not name.startswith("_") and isinstance(value, PackCase)
    ]
    if len(found) != 1:
        raise ValueError(
            f"{module.__name__} must define exactly one public PackCase, found {len(found)}"
        )
    return found[0]


def discover() -> dict[str, PackCase]:
    """Every case in this package (its `__path__`), keyed and sorted by code."""
    found: dict[str, PackCase] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.ispkg or info.name.startswith("_"):
            continue
        case = _case_of(importlib.import_module(f"{__name__}.{info.name}"))
        if case.code in found:
            raise ValueError(f"two cases have the code {case.code} ({info.name})")
        found[case.code] = case
    return dict(sorted(found.items()))


def select(cases: Mapping[str, PackCase], wanted: str | None) -> dict[str, PackCase]:
    """The cases `ACCEPTANCE_CASES` names (comma separated), all when it is unset or empty."""
    codes = [c.strip().upper() for c in (wanted or "").split(",") if c.strip()]
    if not codes:
        return dict(cases)
    unknown = sorted(set(codes) - set(cases))
    if unknown:
        raise ValueError(f"{ENV} names unknown cases {unknown}; known: {sorted(cases)}")
    return {code: case for code, case in cases.items() if code in codes}


CASES: dict[str, PackCase] = select(discover(), os.environ.get(ENV))
