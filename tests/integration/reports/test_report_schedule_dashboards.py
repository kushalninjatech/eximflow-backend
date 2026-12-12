"""Report schedule runs for dashboard targets (#892, ADR 0393 "Dashboard targets") end to end on
the real database: one XLSX sheet or PDF section per widget, each from its report with the
widget's saved view, filters and grouping and the schedule creator's current access; widgets the
creator can't open are listed, not sent; summed row limit, empty skip and widget cap; "Send now"
and tenant isolation. All data is synthetic."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from openpyxl import load_workbook

from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE
from app.services.export_service import ExportSettings
from app.services.report_service import ReportService
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    assign,
    create_role,
    member_id,
    member_with_role,
)
from tests.integration.reports.support import book_data, ok, report
from tests.integration.reports.test_report_schedule_runs import (
    NEXT,
    NOW,
    SLOT,
    emails,
    execute,
    fire,
    make,
    runs,
    schedule_row,
    system,
)
from tests.integration.reports.test_report_schedules_api import URL, sql, user_id

pytestmark = pytest.mark.asyncio

DASHBOARDS = "/api/v1/dashboards"
SAVED = "/api/v1/saved-views"
VIEW_COLUMNS = ["shipment_ref", "customer", "status"]
OVERDUE, BUYERS, SHIPMENTS = (
    "Overdue receivables",
    "Orders by buyer",
    "Shipments: this month / open",
)
ABOUT = "About"
COST_TITLES = {
    CATALOGUE[ReportKey.ORDER_BOOK].column(k).title
    for k in ("supplier", "unit_cost", "balance_cost", "margin_pct")
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
def timer_storage(monkeypatch: pytest.MonkeyPatch, storage: FakeStorage) -> None:
    monkeypatch.setattr("app.clients.storage.factory.get_storage", lambda: storage)


class CapturingRenderer(HtmlOnlyRenderer):
    """The HTML-only stand-in that keeps the HTML it was given."""

    def __init__(self) -> None:
        super().__init__()
        self.pages: list[str] = []

    async def render(self, html: str) -> Any:
        self.pages.append(html)
        return await super().render(html)


def widget(kind: str, title: str | None, key: str, **kw: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "title": title,
        "report_key": key,
        "saved_view_id": None,
        "filters": {},
        "measure": None,
        "group_by": None,
        "chart_kind": None,
        "compare": None,
        "size": "m",
        **kw,
    }


def three_widgets(view_id: str) -> list[dict[str, Any]]:
    return [
        widget(
            "kpi",
            OVERDUE,
            "receivables-ageing",
            measure="outstanding_base",
            compare="previous_period",
        ),
        widget(
            "chart",
            BUYERS,
            "order-book",
            group_by="customer",
            measure="balance_value_base",
            chart_kind="bar",
        ),
        widget("table", SHIPMENTS, "shipment-register", saved_view_id=view_id),
    ]


async def dashboard(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    widgets: list[dict[str, Any]],
    *,
    name: str = "Monday review",
    scope: str = "team",
) -> dict[str, Any]:
    body = {"name": name, "scope": scope, "widgets": widgets}
    return await ok(await client.post(DASHBOARDS, json=body, headers=headers), 201)


async def saved_view(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    made = await ok(
        await client.post(
            SAVED,
            json={
                "page": "report:shipment-register",
                "name": f"Open shipments {uuid.uuid4().hex[:6]}",
                "filters": {},
                "columns": VIEW_COLUMNS,
                "scope": "team",
            },
            headers=headers,
        ),
        201,
    )
    return str(made["id"])


async def schedule(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    recipients: list[dict[str, Any]],
    dashboard_id: str,
    **kw: Any,
) -> dict[str, Any]:
    target = {"kind": "dashboard", "dashboard_id": dashboard_id}
    return await make(client, headers, recipients, target=target, **{"name": "Monday run", **kw})


def sheets(data: bytes) -> dict[str, list[list[Any]]]:
    book = load_workbook(io.BytesIO(data))
    return {
        sheet.title: [list(r) for r in sheet.iter_rows(values_only=True)]
        for sheet in book.worksheets
    }


async def labels(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, **kw: Any
) -> tuple[list[str], int]:
    data = await report(client, headers, key, **kw)
    return [c["label"] for c in data["columns"]], int(data["totals"]["count"])


async def stored(ws: Workspace, storage: FakeStorage, run: dict[str, Any], ext: str) -> bytes:
    return await storage.get(system(ws), f"report-schedules/{run['id']}{ext}")


async def test_ac1_xlsx_sheet_per_widget(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    view = await saved_view(client, owner)
    dash = await dashboard(client, owner, three_widgets(view))
    a, b = await ws.add_member(Role.SALES), await ws.add_member(Role.OPERATIONS)
    ua, ub = await user_id(ws, a), await user_id(ws, b)
    made = await schedule(client, owner, [{"user_id": ua}, {"user_id": ub}], dash["id"])

    await fire(ws, SLOT)
    [run] = await runs(ws, made["id"])
    ageing, ageing_rows = await labels(client, owner, "receivables-ageing")
    buyers, buyer_rows = await labels(client, owner, "order-book", group_by="customer")
    _, shipment_rows = await labels(client, owner, "shipment-register")
    assert buyer_rows > 0
    assert (run["status"], run["error"], run["trigger"]) == ("sent", None, "schedule")
    assert run["row_count"] == ageing_rows + buyer_rows + shipment_rows
    assert run["file_name"] == "dashboard-monday-review-2026-12-02.xlsx"
    assert run["recipient_count"] == 2

    book = sheets(await stored(ws, storage, run, ".xlsx"))
    assert list(book) == [OVERDUE, BUYERS, "Shipments this month  open", ABOUT]
    assert [c for c in book[OVERDUE][0] if c is not None] == ageing
    assert [c for c in book[BUYERS][0] if c is not None] == buyers
    assert book["Shipments this month  open"][0] == [
        CATALOGUE[ReportKey.SHIPMENT_REGISTER].column(k).title for k in VIEW_COLUMNS
    ]
    # The chart widget is a table grouped by customer, with subtotals and the report total.
    first_cells = [str(r[0]) for r in book[BUYERS]]
    assert any(c.startswith("Subtotal") for c in first_cells)
    assert first_cells[-2].startswith("Total")
    table = book["Shipments this month  open"]
    assert str(table[-1][0]).startswith("Total")
    assert not any(str(r[0]).startswith("Subtotal") for r in table)
    assert len(table) > 1 + shipment_rows
    about = dict(book[ABOUT])
    assert about["Dashboard"] == "Monday review"
    assert about["Generated for"] == "Monday run"
    assert "Not included" not in about

    sent = await emails(ws)
    assert [p["to"] for _, p, _ in sent] == sorted(
        [
            (await sql(ws, "SELECT email FROM users WHERE id = :u", u=ua))[0][0],
            (await sql(ws, "SELECT email FROM users WHERE id = :u", u=ub))[0][0],
        ]
    )
    for _, payload, _ in sent:
        assert [x["file_name"] for x in payload["attachments"]] == [run["file_name"]]
        assert payload["attachments"][0]["storage_key"] == f"report-schedules/{run['id']}.xlsx"


async def test_ac2_pdf_section_per_widget(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    view = await saved_view(client, owner)
    dash = await dashboard(client, owner, three_widgets(view))
    member = {"user_id": await user_id(ws, await ws.add_member(Role.SALES))}
    made = await schedule(client, owner, [member], dash["id"], format="pdf")
    renderer = CapturingRenderer()
    monkeypatch.setattr("app.clients.pdf.factory.get_pdf_renderer", lambda: renderer)
    monkeypatch.setattr("app.api.deps.base.get_pdf_renderer", lambda: renderer)

    await fire(ws, SLOT)
    [run] = await runs(ws, made["id"])
    assert (run["status"], run["error"]) == ("sent", None)
    assert run["file_name"].startswith("dashboard-monday-review-2026-12-02")
    [html] = renderer.pages
    assert html.count("<table>") == 3
    assert html.count("<h1>Monday review</h1>") == 1
    positions = [html.index(f"<h2>{t}</h2>") for t in (OVERDUE, BUYERS, SHIPMENTS)]
    assert positions == sorted(positions)
    assert "Not included" not in html

    # Its saved view is gone: that widget is left out and listed.
    await execute(ws, "UPDATE saved_views SET archived_at = now() WHERE id = :v", v=view)
    r = await client.post(f"{URL}/{made['id']}/send-now", headers=owner)
    again = await ok(r, 202)
    assert (again["status"], again["trigger"]) == ("sent", "manual")
    html = renderer.pages[-1]
    assert html.count("<table>") == 2
    assert f"<h2>{SHIPMENTS}</h2>" not in html
    assert "Not included" in html
    assert "its saved view is gone" in html


async def test_ac3_creator_access_and_unavailable_dashboards(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    view = await saved_view(client, owner)
    recipient = [{"user_id": await user_id(ws, await ws.add_member(Role.SALES))}]

    # A viewer's schedule: no cost column in any sheet.
    viewer = await ws.add_member(Role.VIEWER)
    mine = await dashboard(client, owner, three_widgets(view), name="Viewer review")
    theirs = await schedule(client, viewer, recipient, mine["id"], name="Viewer run")
    # The owner's: the creator can't open one widget's report, another's view is archived.
    team = await dashboard(client, owner, three_widgets(view), name="Team review")
    denied = await schedule(client, owner, recipient, team["id"], name="Owner run")
    # Unavailable dashboards.
    only_view = await dashboard(
        client,
        owner,
        [
            widget(
                "table",
                "Only view",
                "shipment-register",
                saved_view_id=await saved_view(client, owner),
            )
        ],
        name="One view",
    )
    archived = await dashboard(client, owner, three_widgets(view), name="Archived")
    empty = await dashboard(client, owner, [], name="Empty")
    personal = await dashboard(client, owner, three_widgets(view), name="Personal", scope="user")
    other = await user_id(ws, await ws.add_member(Role.OPERATIONS))
    gone_ids: dict[str, str] = {}
    for label, d in (
        ("only_view", only_view),
        ("archived", archived),
        ("empty", empty),
        ("personal", personal),
    ):
        gone_ids[label] = (await schedule(client, owner, recipient, d["id"], name=label))["id"]
    [(only_view_view,)] = await sql(
        ws, "SELECT widgets->0->>'saved_view_id' FROM dashboards WHERE id = :d", d=only_view["id"]
    )
    await execute(ws, "UPDATE saved_views SET archived_at = now() WHERE id = :v", v=only_view_view)
    await execute(ws, "UPDATE dashboards SET archived_at = now() WHERE id = :d", d=archived["id"])
    await execute(ws, "UPDATE dashboards SET widgets = '[]'::jsonb WHERE id = :d", d=empty["id"])
    await execute(
        ws, "UPDATE dashboards SET owner_user_id = :u WHERE id = :d", u=other, d=personal["id"]
    )
    # A creator who is no longer an active member.
    ops = await ws.add_member(Role.OPERATIONS)
    lost_dash = await dashboard(client, owner, three_widgets(view), name="Ops review")
    lost = await schedule(client, ops, recipient, lost_dash["id"], name="Ops run")
    await execute(
        ws,
        "UPDATE memberships SET status = 'disabled' WHERE user_id = :u",
        u=await user_id(ws, ops),
    )

    # A member on a full role makes a schedule, then is moved to a role with only finance:read.
    role = await create_role(
        client,
        ws,
        name=f"Finance only {uuid.uuid4().hex[:6]}",
        permissions=["tenant:read", "finance:read"],
        hidden_fields=[],
    )
    fin = await ws.add_member(Role.SALES)
    fin_dash = await dashboard(client, owner, three_widgets(view), name="Finance review")
    fin_run = await schedule(client, fin, recipient, fin_dash["id"], name="Finance run")
    # An untitled widget whose saved view is gone is listed by its report's title.
    spare = await saved_view(client, owner)
    untitled = await dashboard(
        client,
        owner,
        [
            widget("table", BUYERS, "order-book"),
            widget("table", None, "shipment-register", saved_view_id=spare),
        ],
        name="Untitled",
    )
    untitled_run = await schedule(client, owner, recipient, untitled["id"], name="Untitled run")
    await execute(ws, "UPDATE saved_views SET archived_at = now() WHERE id = :v", v=spare)

    await fire(ws, SLOT)  # everyone's schedule with no patch yet
    [viewer_run] = await runs(ws, theirs["id"])
    book = sheets(await stored(ws, storage, viewer_run, ".xlsx"))
    assert not COST_TITLES & {c for rows in book.values() for c in rows[0] if c}
    assert BUYERS in book

    for name in ("only_view", "archived", "empty", "personal"):
        [failed] = await runs(ws, gone_ids[name])
        assert (failed["status"], failed["error"], failed["file_name"]) == (
            "failed",
            "dashboard_unavailable",
            None,
        ), name
        assert (await schedule_row(ws, gone_ids[name]))[0] == "active"
    [lost_run] = await runs(ws, lost["id"])
    assert (lost_run["status"], lost_run["error"]) == ("failed", "creator_no_access")
    assert (await schedule_row(ws, lost["id"]))[0] == "paused"

    [untitled_first] = await runs(ws, untitled_run["id"])
    book = sheets(await stored(ws, storage, untitled_first, ".xlsx"))
    assert list(book) == [BUYERS, ABOUT]
    title = CATALOGUE[ReportKey.SHIPMENT_REGISTER].title
    assert [r[1] for r in book[ABOUT] if r[0] == "Not included"] == [
        f"{title}: its saved view is gone"
    ]

    # The finance-only member's first run has every widget the full role could open.
    [fin_first] = await runs(ws, fin_run["id"])
    assert list(sheets(await stored(ws, storage, fin_first, ".xlsx"))) == [
        OVERDUE,
        BUYERS,
        "Shipments this month  open",
        ABOUT,
    ]
    # Moved to finance:read only, their next run can't open order-book or the shipment register
    # (trade:read): those widgets are left out and the run is not the owner's.
    fin_member = await member_id(client, ws, fin)
    assert (await assign(client, ws, fin_member, str(role["id"]))).status_code == 200
    # And the owner's run on the next slot has one view gone.
    [first] = await runs(ws, denied["id"])
    assert first["status"] == "sent"
    await execute(ws, "UPDATE saved_views SET archived_at = now() WHERE id = :v", v=view)
    await fire(ws, NEXT)
    book = sheets(await stored(ws, storage, (await runs(ws, denied["id"]))[-1], ".xlsx"))
    assert list(book) == [OVERDUE, BUYERS, ABOUT]
    assert [r[1] for r in book[ABOUT] if r[0] == "Not included"] == [
        f"{SHIPMENTS}: its saved view is gone"
    ]
    second = (await runs(ws, fin_run["id"]))[-1]
    assert second["status"] == "sent"
    book = sheets(await stored(ws, storage, second, ".xlsx"))
    assert list(book) == [OVERDUE, ABOUT]
    assert [r[1] for r in book[ABOUT] if r[0] == "Not included"] == [
        f"{BUYERS}: hidden for the schedule's owner",
        f"{SHIPMENTS}: hidden for the schedule's owner",
    ]


async def test_ac4_row_limit_empty_and_widget_cap(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    recipient = [{"user_id": await user_id(ws, await ws.add_member(Role.SALES))}]

    # Rows add up across widgets against the limit.
    both = [
        widget("table", "Book one", "order-book"),
        widget("table", "Book two", "order-book"),
    ]
    _, rows = await labels(client, owner, "order-book")
    assert rows > 0
    over = await schedule(
        client,
        owner,
        recipient,
        (await dashboard(client, owner, both, name="Two books"))["id"],
        name="Over",
    )
    # Nothing to show: every widget has 0 rows.
    nothing = [widget("table", "Yen", "order-book", filters={"currency": "JPY"})]
    quiet = await schedule(
        client,
        owner,
        recipient,
        (await dashboard(client, owner, nothing, name="Quiet"))["id"],
        name="Quiet",
        skip_if_empty=True,
    )
    # 21 widgets: 20 are sent, the 21st is listed.
    many = [widget("table", f"Book {n:02d}", "order-book") for n in range(21)]
    wide = await schedule(
        client,
        owner,
        recipient,
        (await dashboard(client, owner, many, name="Wide"))["id"],
        name="Wide",
    )
    await fire(ws, SLOT)
    [wide_run] = await runs(ws, wide["id"])
    assert wide_run["status"] == "sent"
    assert wide_run["row_count"] == 20 * rows
    book = sheets(await stored(ws, storage, wide_run, ".xlsx"))
    assert len(book) == 21
    assert dict(book[ABOUT])["Not included"] == "Book 20: only the first 20 widgets are included"
    [skipped] = await runs(ws, quiet["id"])
    assert (skipped["status"], skipped["row_count"], skipped["file_name"]) == (
        "skipped_empty",
        0,
        None,
    )
    assert len(await emails(ws)) == 2  # "Two books" and "Wide"

    # The sum of the widgets' rows is what the limit is checked against.
    monkeypatch.setattr(
        "app.services.export_service.export_settings",
        lambda _s: ExportSettings(
            max_rows=2 * rows - 1, ttl=timedelta(days=1), signed_url_ttl=timedelta(seconds=60)
        ),
    )
    keys = set(storage.objects)
    await fire(ws, NEXT)
    last = (await runs(ws, over["id"]))[-1]
    assert (last["status"], last["error"]) == ("failed", "too_many_rows")
    assert (await runs(ws, over["id"]))[0]["status"] == "sent"
    assert len(await emails(ws)) == 2
    assert not [k for k in set(storage.objects) - keys if str(last["id"]) in k]


async def test_ac4_read_budget_and_empty_recheck(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    recipient = [{"user_id": await user_id(ws, await ws.add_member(Role.SALES))}]
    _, rows = await labels(client, owner, "order-book")
    both = [widget("table", "Book one", "order-book"), widget("table", "Book two", "order-book")]
    books = await schedule(
        client, owner, recipient, (await dashboard(client, owner, both, name="Books"))["id"]
    )
    # Every widget is read with the rows left in the budget, not the whole limit.
    budgets: list[int] = []
    real_stream = ReportService.stream

    def stream(self: ReportService, prep: Any, *, batch: int, max_rows: int) -> Any:
        budgets.append(max_rows)
        return real_stream(self, prep, batch=batch, max_rows=max_rows)

    monkeypatch.setattr(ReportService, "stream", stream)
    await fire(ws, SLOT)
    [run] = await runs(ws, books["id"])
    assert run["status"] == "sent"
    assert budgets == [100_000, 100_000 - rows]

    # The count said rows but the read found none (rows left between the two): with
    # skip_if_empty that is a skipped run, no file, no email.
    nothing = [widget("table", "Yen", "order-book", filters={"currency": "JPY"})]
    quiet = await schedule(
        client,
        owner,
        recipient,
        (await dashboard(client, owner, nothing, name="Quiet"))["id"],
        name="Quiet",
        skip_if_empty=True,
    )
    real_count = ReportService.count

    async def count(self: ReportService, prep: Any) -> int:
        return await real_count(self, prep) + 1

    monkeypatch.setattr(ReportService, "count", count)
    keys = set(storage.objects)
    mails = len(await emails(ws))
    await fire(ws, NEXT)
    [skipped] = await runs(ws, quiet["id"])
    assert (skipped["status"], skipped["row_count"], skipped["file_name"]) == (
        "skipped_empty",
        0,
        None,
    )
    assert len(await emails(ws)) == mails + 1  # only the books schedule's second run
    assert not [k for k in set(storage.objects) - keys if str(skipped["id"]) in k]


async def test_ac6_send_now_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, storage: FakeStorage
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    view = await saved_view(client, owner)
    dash = await dashboard(client, owner, three_widgets(view))
    member = {"user_id": await user_id(ws, await ws.add_member(Role.SALES))}
    made = await schedule(client, owner, [member], dash["id"])
    path = f"{URL}/{made['id']}"

    run = await ok(await client.post(f"{path}/send-now", headers=owner), 202)
    assert (run["trigger"], run["status"], run["scheduled_for"]) == ("manual", "sent", None)
    assert run["file_name"] == "dashboard-monday-review-2026-12-01.xlsx"
    assert run["recipient_count"] == 1
    data = await storage.get(system(ws), f"report-schedules/{run['id']}.xlsx")
    assert ABOUT in sheets(data)

    # Another workspace never sees the schedule, its runs or the file.
    theirs = other_ws.headers()
    assert (await client.get(f"{path}/runs", headers=theirs)).status_code == 404
    assert (await client.post(f"{path}/send-now", headers=theirs)).status_code == 404
    assert (await sql(other_ws, "SELECT count(*) FROM report_schedules"))[0][0] == 0
    assert (await sql(other_ws, "SELECT count(*) FROM report_schedule_runs"))[0][0] == 0
    assert not [k for k in storage.objects if str(other_ws.tenant_id) in k and "report-" in k]
    with pytest.raises(Exception, match="not found"):
        await storage.get(system(other_ws), f"report-schedules/{run['id']}.xlsx")

    # A role without trade:read can't list the runs.
    role = await create_role(
        client,
        ws,
        name=f"Tenant only {uuid.uuid4().hex[:6]}",
        permissions=["tenant:read"],
        hidden_fields=[],
    )
    nobody = await member_with_role(client, ws, role)
    assert (await client.get(f"{path}/runs", headers=nobody)).status_code == 403
