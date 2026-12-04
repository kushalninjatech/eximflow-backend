"""Load trade agreements from `app/rules/origin/agreements/*.yaml` (ADR 0287).

Files whose name starts with `_` are test data (the synthetic agreement): `load_agreements()`
skips them unless `include_test=True`, so production never offers them.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from importlib import resources

import yaml

from app.rules.origin.model import Agreement

FOLDER = "agreements"


class AgreementCatalog:
    """The agreements a workspace can fill origin worksheets against, by code."""

    def __init__(self, agreements: Iterable[Agreement]) -> None:
        by_code: dict[str, Agreement] = {}
        for a in agreements:
            if a.code in by_code:
                raise ValueError(f"origin agreement {a.code} is defined twice")
            by_code[a.code] = a
        self._by_code = dict(sorted(by_code.items()))

    def get(self, code: str) -> Agreement | None:
        return self._by_code.get(code)

    def all(self) -> list[Agreement]:
        """Every agreement, ordered by code."""
        return list(self._by_code.values())

    def __len__(self) -> int:
        return len(self._by_code)


def load_agreements(*, include_test: bool = False) -> AgreementCatalog:
    """Every agreement file, validated. Raises on a file that doesn't validate."""
    folder = resources.files(__package__).joinpath(FOLDER)
    names = sorted(
        p.name
        for p in folder.iterdir()
        if p.name.endswith(".yaml") and (include_test or not p.name.startswith("_"))
    )
    return AgreementCatalog(
        Agreement.model_validate(yaml.safe_load(folder.joinpath(n).read_text("utf-8")))
        for n in names
    )


@cache
def production_agreements() -> AgreementCatalog:
    """The agreements the product offers (test files excluded), loaded once."""
    return load_agreements()
