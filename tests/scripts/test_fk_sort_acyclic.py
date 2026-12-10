"""Guard (#870): the tenant-table FK sort has no cycles.

An FK cycle makes `MetaData.sorted_tables` only warn and fall back to an arbitrary order, which
scrambles the workspace purge's delete order (`data_rights.tenant_tables`). Hermetic: model
metadata only, no database.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table
from sqlalchemy.exc import SAWarning

from app.repositories.data_rights import tenant_tables

HOW_TO_FIX = (
    "The tenant-table FK sort has a cycle, so the workspace purge (data_rights.tenant_tables) "
    "would delete parents before children. Mark the back-pointing FK use_alter=True with an "
    "explicit name= matching the migration, as supplier_rfqs.awarded_quote_id and "
    "quotations.source_approval_id do. SQLAlchemy said: {detail}"
)


def assert_sort_acyclic(sort: Callable[[], object]) -> None:
    """Run `sort` with SAWarning turned into an error; fail with the fix instructions on a cycle."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        try:
            sort()
        except SAWarning as exc:
            pytest.fail(HOW_TO_FIX.format(detail=exc), pytrace=False)


def test_tenant_tables_fk_sort_has_no_cycles() -> None:
    assert_sort_acyclic(tenant_tables)


def cyclic_metadata(use_alter: bool) -> MetaData:
    md = MetaData()
    Table(
        "a",
        md,
        Column("id", Integer, primary_key=True),
        Column("b_id", Integer, ForeignKey("b.id")),
    )
    Table(
        "b",
        md,
        Column("id", Integer, primary_key=True),
        Column(
            "a_id",
            Integer,
            ForeignKey("a.id", use_alter=use_alter, name="fk_b_a_id" if use_alter else None),
        ),
    )
    return md


def test_cycle_fails_with_fix_message() -> None:
    md = cyclic_metadata(use_alter=False)
    with pytest.raises(pytest.fail.Exception) as info:
        assert_sort_acyclic(lambda: md.sorted_tables)
    message = str(info.value)
    assert "use_alter=True" in message
    assert "name=" in message
    assert "supplier_rfqs.awarded_quote_id" in message
    assert "quotations.source_approval_id" in message


def test_use_alter_edge_breaks_the_cycle() -> None:
    md = cyclic_metadata(use_alter=True)
    assert_sort_acyclic(lambda: md.sorted_tables)
