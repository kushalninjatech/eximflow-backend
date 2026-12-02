"""The internal AI cost report's arithmetic (ADR 0214, plan §8.8): revenue and margin per meter
from a price file, cost per item, and the week-over-week +50% alert."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.services.ai_cost_report import (
    CostAlert,
    MeterLine,
    TaskLine,
    TenantReport,
    cost_alerts,
    meter_lines,
    parse_prices,
)

D = Decimal


def test_meter_lines_with_and_without_a_price() -> None:
    lines = meter_lines(
        [
            ("document_pages_read", D(100), 30, D("1.2")),
            ("messages_analysed", D(10), 10, D("0.05")),
        ],
        {"document_pages_read": D("0.05")},
    )
    pages, messages = lines
    assert pages.revenue_usd == D("5.0000")
    assert pages.margin_usd == D("3.8000")
    assert pages.cost_per_unit == D("0.0120")
    assert messages.revenue_usd is None
    assert messages.margin_usd is None
    assert MeterLine("x", D(0), 0, D(0)).cost_per_unit is None


def test_alert_when_the_cost_of_one_item_rises_by_half() -> None:
    last = [("document_pages_read", D(10), 10, D("1.5")), ("ai_drafts", D(10), 10, D("1.4"))]
    before = [("document_pages_read", D(10), 10, D("1.0")), ("ai_drafts", D(10), 10, D("1.0"))]
    [alert] = cost_alerts(last, before)
    assert alert == CostAlert("document_pages_read", D("0.1500"), D("0.1000"))
    assert alert.ratio == D("1.50")


def test_no_alert_without_a_comparable_week() -> None:
    assert cost_alerts([("ai_drafts", D(1), 1, D(5))], []) == []
    assert cost_alerts([("ai_drafts", D(1), 1, D(5))], [("ai_drafts", D(1), 1, D(0))]) == []
    assert cost_alerts([("ai_drafts", D(0), 0, D(5))], [("ai_drafts", D(1), 1, D(1))]) == []


def test_prices_are_exact_and_validated() -> None:
    assert parse_prices({"document_pages_read": "0.05", "ai_drafts": 1}) == {
        "document_pages_read": D("0.05"),
        "ai_drafts": D(1),
    }
    for bad in ({"coffee": "1"}, {"ai_drafts": 0.05}, {"ai_drafts": "-1"}, {"ai_drafts": True}):
        with pytest.raises(ValueError, match=r"meter|price"):
            parse_prices(bad)


def test_tenant_totals() -> None:
    r = TenantReport(uuid.uuid4(), "2027-01")
    r.tasks = [TaskLine("document_fields", 3, D("0.3")), TaskLine("shadow_judge", 1, D("0.1"))]
    r.meters = [MeterLine("document_pages_read", D(3), 1, D("0.3"))]
    assert r.cost_usd == D("0.4")  # shadow and unmetered runs cost too
    assert r.metered_cost_usd == D("0.3")
