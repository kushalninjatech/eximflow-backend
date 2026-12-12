"""Dashboard files (#892) without a database: sheet names, one sheet or section per widget,
the About sheet's "Not included" rows, and the dashboard file name."""

from __future__ import annotations

import io
import tempfile
from datetime import UTC, datetime

import pytest
from openpyxl import load_workbook

from app.clients.pdf.fake import HtmlOnlyRenderer
from app.core.record_constants import ExportFormat
from app.services.report_schedule_cadence import parse_cadence
from app.services.report_schedule_runner import dashboard_file_name, dashboard_slug
from app.services.reports.files import (
    DashboardFileBuilder,
    DashboardSection,
    ReportFileBuilder,
    sheet_names,
)
from tests.services.test_report_files import GROUP, GROUP_TOTALS, ROWS, TOTAL, A, B, _layout

ABOUT = [("Dashboard", "Monday review"), ("Generated", "2026-12-03 09:00")]
LEFT_OUT = [("Overdue receivables", "hidden for the schedule's owner")]


def _section(title: str, grouped: bool = True) -> DashboardSection:
    return DashboardSection(
        title=title,
        layout=_layout(GROUP if grouped else None),
        group_totals=GROUP_TOTALS,
        group_labels={A: "Alpha GmbH", B: "Beta"},
        total=TOTAL,
    )


def test_sheet_names_builder_and_slug() -> None:
    assert sheet_names(["Shipments: this month / open"], "About") == ["Shipments this month  open"]
    assert sheet_names(["x" * 40], "About") == ["x" * 31]
    assert sheet_names([""], "About") == ["Report"]
    assert sheet_names(["[:*?/\\]"], "About") == ["Report"]
    assert sheet_names(["Orders", "orders", "ORDERS"], "About") == [
        "Orders",
        "orders (2)",
        "ORDERS (3)",
    ]
    assert sheet_names(["About", "about"], "About") == ["About (2)", "about (3)"]
    long = "y" * 31
    names = sheet_names([long, long], "About")
    assert names == [long, "y" * 27 + " (2)"]
    assert all(len(n) <= 31 for n in names)
    # A clash that the cut base would create is also resolved.
    assert sheet_names(["y" * 31, "y" * 27 + " (2)", "y" * 31], "About")[2] == "y" * 27 + " (3)"

    with tempfile.SpooledTemporaryFile() as spool, pytest.raises(ValueError, match="XLSX or PDF"):
        DashboardFileBuilder(ExportFormat.CSV, spool, title="D", about=[], not_included=[])

    cadence = parse_cadence({"frequency": "daily", "time": "09:00", "timezone": "Asia/Kolkata"})
    now = datetime(2026, 12, 3, 3, 30, tzinfo=UTC)
    assert dashboard_slug("Monday review!") == "monday-review"
    assert dashboard_slug("***") == "dashboard"
    assert dashboard_slug("a" * 39 + " b c") == "a" * 39
    assert (
        dashboard_file_name("Monday review", ".xlsx", cadence, now)
        == "dashboard-monday-review-2026-12-03.xlsx"
    )


async def test_xlsx_one_sheet_per_widget_and_about() -> None:
    with tempfile.SpooledTemporaryFile() as spool:
        builder = DashboardFileBuilder(
            ExportFormat.XLSX, spool, title="Monday review", about=ABOUT, not_included=LEFT_OUT
        )
        first = builder.section(_section("Orders by buyer"))
        first.add(ROWS[:1])
        first.add(ROWS[1:])
        second = builder.section(_section("Orders by buyer", grouped=False))
        second.add(ROWS)
        rendered = await builder.finish(None)
        assert builder.rows_written == 6
    assert rendered.extension == ".xlsx"
    book = load_workbook(io.BytesIO(rendered.data))
    assert book.sheetnames == ["Orders by buyer", "Orders by buyer (2)", "About"]
    one = [list(r) for r in book["Orders by buyer"].iter_rows(values_only=True)]
    assert [one[1][0], one[4][0], one[-2][0]] == ["Alpha GmbH", "Subtotal (2)", "Total (3)"]
    two = [list(r) for r in book["Orders by buyer (2)"].iter_rows(values_only=True)]
    assert len(two) == 1 + 3 + 2
    about = [list(r) for r in book["About"].iter_rows(values_only=True)]
    assert about == [
        ["Dashboard", "Monday review"],
        ["Generated", "2026-12-03 09:00"],
        ["Not included", "Overdue receivables: hidden for the schedule's owner"],
    ]


async def test_xlsx_single_report_output_is_unchanged() -> None:
    """A dashboard sheet is the report's sheet: same cells as a single-report file."""
    with tempfile.SpooledTemporaryFile() as spool:
        single = ReportFileBuilder(
            ExportFormat.XLSX,
            _layout(),
            spool,
            group_totals=GROUP_TOTALS,
            group_labels={A: "Alpha GmbH", B: "Beta"},
        )
        single.add(ROWS)
        alone = await single.finish(TOTAL, None)
    with tempfile.SpooledTemporaryFile() as spool:
        dash = DashboardFileBuilder(ExportFormat.XLSX, spool, title="D", about=[], not_included=[])
        dash.section(_section("Order book")).add(ROWS)
        combined = await dash.finish(None)
    sheet_a = load_workbook(io.BytesIO(alone.data))["Order book"]
    sheet_b = load_workbook(io.BytesIO(combined.data))["Order book"]
    assert [list(r) for r in sheet_a.iter_rows(values_only=True)] == [
        list(r) for r in sheet_b.iter_rows(values_only=True)
    ]


async def test_pdf_one_section_per_widget() -> None:
    with tempfile.SpooledTemporaryFile() as spool:
        builder = DashboardFileBuilder(
            ExportFormat.PDF, spool, title="Monday review", about=ABOUT, not_included=LEFT_OUT
        )
        builder.section(_section("Orders by buyer")).add(ROWS)
        builder.section(_section("Open <b>items</b>", grouped=False)).add(ROWS)
        rendered = await builder.finish(HtmlOnlyRenderer())
    html = rendered.data.decode()
    assert html.count("<table>") == 2
    assert html.index("<h2>Orders by buyer</h2>") < html.index("Open &lt;b&gt;items&lt;/b&gt;")
    assert html.count("<h1>Monday review</h1>") == 1
    assert "Dashboard: Monday review" in html
    assert "Subtotal (2)" in html
    assert "Total (3)" in html
    assert "Overdue receivables: hidden for the schedule&#39;s owner" in html
    assert "<script" not in html
