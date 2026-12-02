"""`scripts/ai_cost_report.py` and `scripts/ai_allowances.py` (ADR 0214): arguments, rendering,
the alert exit code; the database parts run in the integration suite."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.services.ai_cost_report import CostAlert, MeterLine, TaskLine, TenantReport
from scripts import ai_allowances, ai_cost_report

D = Decimal
TENANT = uuid.UUID("01890000-0000-7000-8000-0000000000aa")


def report(alert: bool = False) -> TenantReport:
    r = TenantReport(TENANT, "2027-01")
    r.meters = [MeterLine("document_pages_read", D(30), 10, D("0.6"), D("1.5"))]
    r.tasks = [TaskLine("document_fields", 12, D("0.7"))]
    if alert:
        r.alerts = [CostAlert("document_pages_read", D("0.03"), D("0.02"))]
    return r


def test_text_report_shows_cost_revenue_margin_and_alerts() -> None:
    out = ai_cost_report.render_text([report(alert=True)])
    assert "model cost USD 0.7000" in out
    assert "document_pages_read" in out
    assert "1.5000" in out  # revenue
    assert "0.9000" in out  # margin
    assert "ALERT document_pages_read" in out
    assert "x1.50" in out


def test_json_report_keeps_money_as_strings() -> None:
    [body] = json.loads(ai_cost_report.render_json([report()]))
    assert body["tenant_id"] == str(TENANT)
    assert body["meters"][0]["margin_usd"] == "0.9"
    assert body["meters"][0]["cost_per_unit"] == "0.0200"
    assert body["tasks"] == [{"task": "document_fields", "runs": 12, "cost_usd": "0.7"}]


def test_arguments() -> None:
    args = ai_cost_report.parse_args(["--period", "2027-01", "--format", "json"])
    assert args.period == date(2027, 1, 1)
    assert args.tenant is None
    with pytest.raises(SystemExit):
        ai_cost_report.parse_args(["--period", "Jan"])


async def test_main_exits_2_on_an_alert_when_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, Any] = {}

    async def fake_build(sessions: object, **kw: Any) -> list[TenantReport]:
        seen.update(kw)
        return [report(alert=True)]

    monkeypatch.setattr(ai_cost_report, "build_report", fake_build)
    prices = tmp_path / "prices.json"
    prices.write_text('{"document_pages_read": "0.05"}')
    assert await ai_cost_report.main(["--prices", str(prices), "--fail-on-alert"]) == 2
    assert seen["prices"] == {"document_pages_read": D("0.05")}
    assert await ai_cost_report.main([]) == 0
    assert "ALERT" in capsys.readouterr().out


def test_allowance_arguments() -> None:
    args = ai_allowances.parse_args(
        [str(TENANT), "document_pages_read", "500", "--behaviour", "continue"]
    )
    assert (args.tenant, args.meter, args.included, args.behaviour) == (
        TENANT,
        Meter.DOCUMENT_PAGES_READ,
        D(500),
        AllowanceBehaviour.CONTINUE,
    )
    assert ai_allowances.included("none") is None
    for bad in ("-1", "lots", "NaN"):
        with pytest.raises(argparse.ArgumentTypeError):
            ai_allowances.included(bad)
    with pytest.raises(SystemExit):
        ai_allowances.parse_args([str(TENANT), "coffee", "1"])
