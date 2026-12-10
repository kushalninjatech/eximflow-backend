"""The kind of a sheet from its headers, rules only (#684, AC1)."""

from __future__ import annotations

import pytest

from app.core.integration_constants import ImportKind
from app.services.onboarding.readers.spreadsheet import pick_kind


@pytest.mark.parametrize(
    ("headers", "kind"),
    [
        (["Company name", "Country", "VAT number", "Email"], ImportKind.PARTIES),
        (["SKU", "Product name", "HS code", "Unit"], ImportKind.PRODUCTS),
        # "Job title" is a contacts-only column; without it the sheet reads as parties too.
        (["Contact name", "Company", "Email", "Job title"], ImportKind.CONTACTS),
    ],
)
def test_picks_parties_products_contacts(headers: list[str], kind: ImportKind) -> None:
    assert pick_kind(headers, {}) is kind


def test_tie_or_none_is_unclear() -> None:
    # parties and contacts map the same number of columns: a person decides
    assert pick_kind(["Contact name", "Company", "Email"], {}) is None
    assert pick_kind(["Company", "Contact name"], {}) is None
    # nothing qualifies
    assert pick_kind(["Foo", "Bar", "Baz"], {}) is None
    assert pick_kind([], {}) is None
    assert pick_kind(["Country", "Email"], {}) is None
