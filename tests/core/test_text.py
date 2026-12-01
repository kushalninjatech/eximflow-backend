from __future__ import annotations

import pytest

from app.core.reference_constants import UnitKind, check_in
from app.core.text import ascii_fold


@pytest.mark.parametrize(
    ("raw", "folded"),
    [
        ("Hamburg", "Hamburg"),
        ("Göteborg", "Goteborg"),
        ("São Paulo", "Sao Paulo"),
        ("Østerby Havn", "Osterby Havn"),
        ("Łódź", "Lodz"),
        ("Straße", "Strasse"),
        ("Ærøskøbing", "AEroskobing"),
        ("İzmir", "Izmir"),
        ("北京", ""),
    ],
)
def test_ascii_fold(raw: str, folded: str) -> None:
    assert ascii_fold(raw) == folded


def test_check_in_lists_every_value() -> None:
    assert check_in("kind", UnitKind) == (
        "kind IN ('weight', 'volume', 'length', 'area', 'count', 'packaging')"
    )
