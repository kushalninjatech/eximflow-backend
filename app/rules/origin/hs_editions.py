"""HS editions of agreements' product-specific rules (#943, ADR 0287 amendment).

An agreement's rules are written in one HS edition (`Agreement.hs_edition`); products and inputs
carry HS 2022 codes. Where the WCO amended a subheading after the agreement's edition, matching
the HS 2022 code against the old rule can give a false pass, so the worksheet is refused instead
(part 1: fail safe; mapping through the correlation tables is a follow-up).

`hs_editions.yaml` lists, per newer edition, the subheadings Table I of the WCO correlation tables
gives as new or changed in scope. A code changed since edition E when any later edition lists it:
a HS 2022 code not on the 2022 list existed unchanged in HS 2017, so the 2017 list can be read
with the same code, and so on back.

Pure (hard rule 6): packaged data, no database, no clock.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from importlib import resources

import yaml

from app.rules.origin.engine import SHIFT_DIGITS
from app.rules.origin.model import Agreement, HsEdition, MaterialInput

FILE = "hs_editions.yaml"
_ORDER = list(HsEdition)


class HsEditionChangedError(ValueError):
    """A code the check depends on was amended after the agreement's HS edition."""

    def __init__(self, agreement: str, edition: HsEdition, hs_code: str, index: int | None) -> None:
        where = "product" if index is None else f"input {index}"
        super().__init__(f"{agreement}: {where} HS {hs_code} changed after {edition.value}")
        self.agreement = agreement
        self.edition = edition
        self.hs_code = hs_code
        # None = the product; else the input's 0-based index.
        self.index = index


@cache
def amended() -> Mapping[HsEdition, frozenset[str]]:
    """The 6-digit codes each edition amended, loaded once from hs_editions.yaml."""
    raw = yaml.safe_load(resources.files(__package__).joinpath(FILE).read_text("utf-8"))
    return {HsEdition(edition): frozenset(entry["codes"]) for edition, entry in raw.items()}


def changed_since(edition: HsEdition) -> frozenset[str]:
    """Codes amended by any edition after `edition` (empty for HS2022)."""
    lists = amended()
    later = _ORDER[_ORDER.index(edition) + 1 :]
    return frozenset().union(*(lists.get(e, frozenset()) for e in later))


def is_changed(edition: HsEdition, hs_code: str) -> bool:
    """6+ digits: hs_code[:6] in changed_since(edition). 4 digits: any changed code starts with
    it."""
    changed = changed_since(edition)
    if len(hs_code) >= 6:
        return hs_code[:6] in changed
    return any(code.startswith(hs_code) for code in changed)


def check_edition(agreement: Agreement, *, hs_code: str, inputs: Sequence[MaterialInput]) -> None:
    """Raise HsEditionChangedError for the product, then the first non-originating input on a
    tariff-shift rule, whose code changed since agreement.hs_edition. No-op for HS2022."""
    edition = agreement.hs_edition
    if edition is HsEdition.HS2022:
        return
    if is_changed(edition, hs_code):
        raise HsEditionChangedError(agreement.code, edition, hs_code, None)
    psr = agreement.rule_for(hs_code)
    if psr is None or psr.rule not in SHIFT_DIGITS:
        return
    originating = agreement.originating_countries
    for index, item in enumerate(inputs):
        if item.origin in originating:
            continue
        if is_changed(edition, item.hs_code):
            raise HsEditionChangedError(agreement.code, edition, item.hs_code, index)
