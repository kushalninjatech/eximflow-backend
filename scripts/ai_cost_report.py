"""Internal AI cost report (ADR 0214, AI plan §8.8): cost per meter, per job and per tenant,
against revenue per meter when prices are given, with week-over-week alerts (+50% per item).

uv run python scripts/ai_cost_report.py                       # every active tenant, this month
uv run python scripts/ai_cost_report.py --tenant <uuid> --period 2027-01
uv run python scripts/ai_cost_report.py --prices prices.json --format json
uv run python scripts/ai_cost_report.py --fail-on-alert       # exit 2 when an alert fired (cron)

`prices.json` maps meters to USD per unit as strings ({"document_pages_read": "0.05"}); prices are
the owner's decision and live outside the repository. Model cost is internal: never share this
report with a workspace. Each tenant is read in its own RLS transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from app.core.ai_usage import parse_period
from app.db.session import SessionFactory
from app.services.ai_cost_report import TenantReport, build_report, parse_prices


def _money(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:.4f}"


def render_text(reports: Sequence[TenantReport]) -> str:
    lines: list[str] = []
    for r in reports:
        lines.append(
            f"tenant {r.tenant_id}  period {r.period}  model cost USD {_money(r.cost_usd)}"
        )
        lines.append(
            "  meter                    quantity    events    cost USD  per unit  revenue  margin"
        )
        for m in r.meters:
            lines.append(
                f"  {m.meter:<24} {m.quantity:>9} {m.events:>9} {_money(m.cost_usd):>11}"
                f" {_money(m.cost_per_unit):>9} {_money(m.revenue_usd):>8} {_money(m.margin_usd):>7}"
            )
        lines.append("  job (task)                    runs    cost USD")
        for t in r.tasks:
            lines.append(f"  {t.task:<28} {t.runs:>6} {_money(t.cost_usd):>11}")
        for a in r.alerts:
            lines.append(
                f"  ALERT {a.meter}: cost per item {_money(a.week_before)} -> "
                f"{_money(a.last_week)} USD (x{a.ratio}) week over week"
            )
    return "\n".join(lines)


def render_json(reports: Sequence[TenantReport]) -> str:
    def report(r: TenantReport) -> dict[str, object]:
        return {
            "tenant_id": str(r.tenant_id),
            "period": r.period,
            "cost_usd": str(r.cost_usd),
            "metered_cost_usd": str(r.metered_cost_usd),
            "meters": [
                {
                    "meter": m.meter,
                    "quantity": str(m.quantity),
                    "events": m.events,
                    "cost_usd": str(m.cost_usd),
                    "cost_per_unit": None if m.cost_per_unit is None else str(m.cost_per_unit),
                    "revenue_usd": None if m.revenue_usd is None else str(m.revenue_usd),
                    "margin_usd": None if m.margin_usd is None else str(m.margin_usd),
                }
                for m in r.meters
            ],
            "tasks": [
                {"task": t.task, "runs": t.runs, "cost_usd": str(t.cost_usd)} for t in r.tasks
            ],
            "alerts": [
                {
                    "meter": a.meter,
                    "last_week": str(a.last_week),
                    "week_before": str(a.week_before),
                    "ratio": str(a.ratio),
                }
                for a in r.alerts
            ],
        }

    return json.dumps([report(r) for r in reports], indent=2)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--tenant", type=uuid.UUID, default=None)
    parser.add_argument("--period", type=parse_period, default=None, help="e.g. 2027-01")
    parser.add_argument("--prices", type=Path, default=None, help="JSON: meter -> USD per unit")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--fail-on-alert", action="store_true")
    return parser.parse_args(argv)


async def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    prices = parse_prices(json.loads(args.prices.read_text())) if args.prices else {}
    reports = await build_report(
        SessionFactory, tenant_id=args.tenant, period=args.period, prices=prices
    )
    print(render_json(reports) if args.format == "json" else render_text(reports))
    if args.fail_on_alert and any(r.alerts for r in reports):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
