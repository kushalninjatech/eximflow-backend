"""The BOM cycle walk (ADR 0730 §4), on in-memory edges: a component may not be the product itself
nor reach it through active BOM lines at any depth."""

from __future__ import annotations

import uuid

import pytest

from app.services.bom_service import find_cycle

A, B, C, D, E = (uuid.UUID(int=i) for i in range(1, 6))


@pytest.mark.parametrize(
    ("edges", "product", "components", "path"),
    [
        pytest.param([], A, [A], [A], id="self"),
        pytest.param([(B, A)], A, [B], [B, A], id="two-cycle A-B-A"),
        pytest.param([(B, C), (C, A)], A, [B], [B, C, A], id="three-cycle A-B-C-A"),
        pytest.param([(A, B), (B, C)], C, [A], [A, B, C], id="ticket example: C takes A"),
        pytest.param([(B, C), (B, D), (C, E), (D, E)], A, [B], None, id="diamond without cycle"),
        pytest.param([(B, C), (C, D)], A, [B, E], None, id="chain not reaching the product"),
        pytest.param([(A, B), (B, C)], A, [D], None, id="product's own edges are replaced"),
        pytest.param([(C, D), (D, A)], A, [B, C], [C, D, A], id="second component cycles"),
        pytest.param([(B, C), (C, B)], A, [B], None, id="cycle elsewhere is not this product's"),
    ],
)
def test_cycle_paths(
    edges: list[tuple[uuid.UUID, uuid.UUID]],
    product: uuid.UUID,
    components: list[uuid.UUID],
    path: list[uuid.UUID] | None,
) -> None:
    assert find_cycle(edges, product, components) == path


def test_shortest_path_is_reported() -> None:
    edges = [(B, C), (C, D), (D, A), (B, A)]
    assert find_cycle(edges, A, [B]) == [B, A]
