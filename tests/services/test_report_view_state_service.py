"""Saved view state checks and groups-only data in the report service (#603, hermetic)."""

from __future__ import annotations

import pytest

from app.core.exceptions import ValidationFailedError
from app.core.report_constants import ReportKey
from app.repositories.reports import Aggregate, Amount, GroupAggregate, ReportTotals
from tests.services.test_report_service import ALPHA, FakeReports, _service, frozen  # noqa: F401


async def test_check_view_checks_sort_and_columns() -> None:
    s = _service()
    await s.check_view(
        ReportKey.ORDER_BOOK,
        filters={},
        group_by=None,
        shared=False,
        sort="-days_late",
        columns=["order_ref", "customer"],
    )
    with pytest.raises(ValidationFailedError) as e:
        await s.check_view(
            ReportKey.ORDER_BOOK, filters={}, group_by=None, shared=False, sort="planet"
        )
    assert e.value.details["code"] == "unknown_sort"
    with pytest.raises(ValidationFailedError) as e:
        await s.check_view(
            ReportKey.ORDER_BOOK,
            filters={},
            group_by=None,
            shared=False,
            columns=["order_ref", "planet", "mars"],
        )
    assert e.value.details == {
        "field": "columns",
        "code": "unknown_column",
        "unknown": ["planet", "mars"],
    }


async def test_shared_views_check_sort_and_columns_with_least_visibility() -> None:
    s = _service()
    for kw in ({"sort": "unit_cost"}, {"columns": ["order_ref", "supplier"]}):
        await s.check_view(ReportKey.ORDER_BOOK, filters={}, group_by=None, shared=False, **kw)  # type: ignore[arg-type]
        with pytest.raises(ValidationFailedError):
            await s.check_view(
                ReportKey.ORDER_BOOK,
                filters={},
                group_by=None,
                shared=True,
                **kw,  # type: ignore[arg-type]
            )


def _grouped() -> FakeReports:
    reports = FakeReports()
    reports.totals_result = ReportTotals(
        Aggregate(2, {"balance_value": [Amount("EUR", 3)]}),  # type: ignore[arg-type]
        [
            GroupAggregate(ALPHA, "Alpha", Aggregate(1, {"balance_value": []})),
            GroupAggregate(None, "None", Aggregate(1, {"balance_value": []})),
        ],
    )
    return reports


async def test_data_groups_only_skips_the_page_query() -> None:
    reports = _grouped()
    data = await _service(reports=reports).data(
        "order-book",
        filters=None,
        group_by="customer",
        sort=None,
        cursor="ignored",
        limit=1,
        groups_only=True,
    )
    assert reports.requests == []  # the page query never ran
    assert reports.groups_asked == [None]
    assert (data.rows, data.next_cursor) == ([], None)
    assert [g.key for g in data.groups] == [str(ALPHA), None]
    assert data.totals.count == 2


async def test_data_groups_only_needs_a_grouping() -> None:
    for key, group in (("order-book", None), ("sales", None)):
        with pytest.raises(ValidationFailedError) as e:
            await _service(reports=_grouped()).data(
                key,
                filters=None,
                group_by=group,
                sort=None,
                cursor=None,
                limit=None,
                groups_only=True,
            )
        assert e.value.details["code"] == "group_by_required"


async def test_data_groups_only_refuses_too_many_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.report_service.REPORT_MAX_GROUPS", 1)
    with pytest.raises(ValidationFailedError) as e:
        await _service(reports=_grouped()).data(
            "order-book",
            filters=None,
            group_by="customer",
            sort=None,
            cursor=None,
            limit=None,
            groups_only=True,
        )
    assert e.value.details == {"field": "group_by", "code": "too_many_groups", "max": 1}


async def test_data_groups_only_keeps_report_permissions() -> None:
    from app.core.exceptions import PermissionDeniedError

    with pytest.raises(PermissionDeniedError):
        await _service(permissions=frozenset(), reports=_grouped()).data(
            "order-book",
            filters=None,
            group_by="customer",
            sort=None,
            cursor=None,
            limit=None,
            groups_only=True,
        )
