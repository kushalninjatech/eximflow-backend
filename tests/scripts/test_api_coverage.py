# The plan writes screen ranges with en dashes (`PTY-01–03`).
# ruff: noqa: RUF001, RUF003
"""`scripts/api_coverage.py` (ADR 0081): the plan's shorthand, statuses, the rewrite, the CI check,
and the real plan against the live OpenAPI (including every route's `x-screens`)."""

from __future__ import annotations

from typing import Any

import pytest
from scripts.api_coverage import Route

from app.api.screens import screens
from scripts import api_coverage as cov

ROUTES = [
    Route("GET", "/parties"),
    Route("POST", "/parties"),
    Route("GET", "/parties/{party_id}"),
    Route("PATCH", "/parties/{party_id}"),
    Route("DELETE", "/parties/{party_id}"),
    Route("GET", "/parties/{party_id}/addresses"),
    Route("POST", "/parties/{party_id}/addresses"),
    Route("PATCH", "/parties/{party_id}/addresses/{address_id}"),
    Route("GET", "/shipments/timeline"),
    Route("GET", "/shipments/calendar"),
    Route("GET", "/documents/{document_id}/fields"),
    Route("PATCH", "/documents/{document_id}/fields/{field_key}"),
    Route("POST", "/documents/{document_id}/fields/{field_key}/confirm"),
    Route("GET", "/documents/{document_id}/pages/{page_number}.png"),
    Route("POST", "/memory/{memory_id}/confirm"),
    Route("POST", "/memory/{memory_id}/reject"),
    Route("POST", "/approvals/{approval_id}/approve"),
    Route("GET", "/approvals"),
    Route("GET", "/approvals/{approval_id}"),
    Route("POST", "/approvals/{approval_id}/reject"),
    Route("GET", "/automations"),
    Route("PUT", "/automations/{key}/policy"),
    Route("GET", "/integrations"),
    Route("POST", "/integrations/{provider}/connect"),
    Route("DELETE", "/integrations/{provider}"),
    Route("GET", "/freight-quotes/{freight_quote_id}"),
    Route("POST", "/freight-quotes/{freight_quote_id}/select"),
    Route("GET", "/healthz"),
]


def labels(cell: str) -> list[str]:
    return [e.label for e in cov.expand(cell)]


# ---------------------------------------------------------------- expanding the shorthand


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("`GET/POST /parties`", ["GET /parties", "POST /parties"]),
        (
            "`GET /registrations` · `POST` · `PATCH/DELETE /registrations/{id}`",
            [
                "GET /registrations",
                "POST /registrations",
                "PATCH /registrations/{id}",
                "DELETE /registrations/{id}",
            ],
        ),
        (
            "`GET /shipments/timeline` · `/calendar` · `/map`",
            ["GET /shipments/timeline", "GET /shipments/calendar", "GET /shipments/map"],
        ),
        (
            "`GET /parties/{id}/memory` · `POST /memory/{id}/confirm, /reject`",
            ["GET /parties/{id}/memory", "POST /memory/{id}/confirm", "POST /memory/{id}/reject"],
        ),
        (
            "`/saved-views` CRUD",
            [
                "GET /saved-views",
                "POST /saved-views",
                "GET /saved-views/{id}",
                "PATCH /saved-views/{id}",
                "DELETE /saved-views/{id}",
            ],
        ),
        (
            "`/approvals` list/get/approve/reject",
            [
                "GET /approvals",
                "GET /approvals/{id}",
                "POST /approvals/{id}/approve",
                "POST /approvals/{id}/reject",
            ],
        ),
        ("`POST /shipments/{id}/transitions {to, reason}`", ["POST /shipments/{id}/transitions"]),
        ("`GET /audit?subject_type=&subject_id=`", ["GET /audit"]),
        ("`POST /purser/conversations` (streams over `/stream`)", ["POST /purser/conversations"]),
        ("—", []),
        ("Certificates and SDS", []),
        ("`POST /documents` with any `subject_type/subject_id`", ["POST /documents"]),
    ],
)
def test_expand(cell: str, expected: list[str]) -> None:
    assert labels(cell) == expected


def test_crud_plus_actions_are_record_actions() -> None:
    out = labels("`/orders/quotations` CRUD + `/revise` `/accept`")
    assert out[-2:] == ["/orders/quotations/{id}/revise", "/orders/quotations/{id}/accept"]
    assert len(out) == 7


def test_ellipsis_and_trailing_ellipsis_match_real_routes() -> None:
    cell = "`GET/PATCH /documents/{id}/fields…` · `POST …/confirm`"
    found = [e for e in cov.expand(cell) if any(e.matches(r) for r in ROUTES)]
    assert len(found) == 3
    pages = cov.expand("`GET /documents/{id}` · `…/pages/{n}.png`")[1]
    assert pages.matches(Route("GET", "/documents/{document_id}/pages/{page_number}.png"))
    # `…/{id}/select` after a record path means the collection's records.
    select = cov.expand("`GET /freight-quotes/{id}` · `POST …/{id}/select`")[1]
    assert select.matches(Route("POST", "/freight-quotes/{freight_quote_id}/select"))
    connect = cov.expand("`GET /integrations` · `POST …/connect, …/sync` · `DELETE …`")
    assert [any(e.matches(r) for r in ROUTES) for e in connect] == [True, True, False, True]
    policy = cov.expand("`/approvals` list/get · `/automations` · `PUT …/policy`")[-1]
    assert policy.matches(Route("PUT", "/automations/{key}/policy"))


def test_screen_ids_expand_ranges_and_lists() -> None:
    assert cov.expand_screens("PTY-01–03") == ["PTY-01", "PTY-02", "PTY-03"]
    assert cov.expand_screens("QUO-01/02/05") == ["QUO-01", "QUO-02", "QUO-05"]
    assert cov.expand_screens("PTY-03b/c, SO-02a") == ["PTY-03b", "PTY-03c", "SO-02a"]
    assert cov.expand_screens("PRD-01–03a") == ["PRD-01", "PRD-02", "PRD-03", "PRD-03a"]
    assert cov.expand_screens("every History tab, shell") == []


# ---------------------------------------------------------------- statuses and the rewrite

PLAN = """# Plan

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET/POST /parties` · `GET/PATCH/DELETE /parties/{id}` | Parties | PTY-01–03 | C0 | change (add tax ids) |
| `…/addresses` (CRUD) | Addresses | PTY-03b | C0 | main |
| `GET /search` | Search | SH-03 | C0 | new (one day) |
| `GET /shipments/timeline` · `/calendar` | Views | SHP-01 | C2 | wip:glue |
| — | Security | SET-15 | C0 | no API: Clerk |

## 17. Totals

<!-- api-coverage:totals -->
old
<!-- /api-coverage:totals -->

Tail text.
"""


def test_statuses_follow_the_live_routes_and_keep_notes() -> None:
    rows = cov.parse_plan(PLAN)
    assert [r.status for r in rows] == ["change", "main", "new", "wip:glue", None]
    results = [cov.assess(r, ROUTES) for r in rows]
    assert [r.status if r else None for r in results] == ["change", "change", "new", "main", None]
    out = cov.rewrite(PLAN, ROUTES)
    assert "| PTY-01–03 | C0 | change (add tax ids) |" in out
    assert "| C0 | change — missing: `GET /…/addresses/{id}`, `DELETE /…/addresses/{id}` |" in out
    assert "| C0 | new (one day) |" in out
    assert "| SHP-01 | C2 | main |" in out
    assert "| SET-15 | C0 | no API: Clerk |" in out
    assert "old" not in out.split("## 17. Totals")[1]
    assert out.endswith("Tail text.\n")


def test_rewrite_is_idempotent_and_keeps_the_generated_list_out_of_notes() -> None:
    once = cov.rewrite(PLAN, ROUTES)
    assert cov.rewrite(once, ROUTES) == once
    (addresses,) = [r for r in cov.parse_plan(once) if "addresses" in r.endpoint_cell]
    assert addresses.note == ""


@pytest.mark.parametrize(
    ("cell", "note"),
    [
        (
            "main (validated by the pack (ADR 0119); board)",
            "validated by the pack (ADR 0119); board",
        ),
        ("main ((validated (ADR 0119)))", "validated (ADR 0119)"),
        ("main (a) and (b)", "(a) and (b)"),
        ("change (plain note)", "plain note"),
        ("main", ""),
    ],
)
def test_notes_with_inner_parentheses_round_trip(cell: str, note: str) -> None:
    """The note is unwrapped only when its outer parentheses match each other, so a note that
    contains parentheses isn't wrapped once more on every run."""
    status, parsed = cov.parse_status(cell)
    assert parsed == note
    assert status is not None
    row = cov.Row(
        line=0, cells=["`GET /x`"], endpoints=[], screens=[], phase="C0", status=status, note=parsed
    )
    rendered = cov.status_cell(row, cov.Assessment(status))
    assert cov.parse_status(rendered) == (status, parsed)


def test_totals_count_endpoints_by_status_and_phase() -> None:
    block = cov.totals(cov.parse_plan(PLAN), ROUTES)
    assert f"**{len(ROUTES)} routes**" in block
    assert "| `new` | 3 |" in block  # search + two address endpoints
    assert "| C0 | 3 |" in block
    assert "- `GET /healthz`" in block  # unmapped routes are listed


def test_rewrite_removes_the_totals_block() -> None:
    out = cov.rewrite(PLAN, ROUTES)
    assert cov.TOTALS_START not in out
    assert cov.TOTALS_END not in out
    assert "## 17. Totals\n\nTail text.\n" in out
    assert cov.rewrite(out, ROUTES) == out  # a plan without the block gets none back


def test_totals_flag_prints_and_writes_nothing(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN, "utf-8")
    spec = {"paths": {f"/api/v1{r.path}": {r.method.lower(): {}} for r in ROUTES}}
    monkeypatch.setattr(cov, "build_spec", lambda: spec)
    assert cov.main(["--plan", str(plan), "--totals"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(cov.TOTALS_START)
    assert out == cov.totals(cov.parse_plan(PLAN), cov.live_routes(spec)) + "\n"
    assert "| `new` |" in out
    assert plan.read_text("utf-8") == PLAN


def test_check_flags_a_main_row_whose_route_is_missing() -> None:
    plan = PLAN.replace(
        "| `GET /search` | Search | SH-03 | C0 | new (one day) |",
        "| `GET /search` | Search | SH-03 | C0 | main |",
    )
    problems = cov.false_claims(cov.parse_plan(plan), ROUTES)
    assert len(problems) == 2  # the search row and the addresses row
    assert any("GET /search" in p for p in problems)
    assert cov.false_claims(cov.parse_plan(cov.rewrite(plan, ROUTES)), ROUTES) == []


def test_check_flags_a_change_row_with_no_route() -> None:
    plan = PLAN.replace("new (one day)", "change (soon)")
    assert any("change" in p for p in cov.false_claims(cov.parse_plan(plan), ROUTES))


def test_main_check_mode_returns_nonzero_on_a_false_claim(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN.replace("new (one day)", "main"), "utf-8")
    spec = {"paths": {f"/api/v1{r.path}": {r.method.lower(): {}} for r in ROUTES}}
    monkeypatch.setattr(cov, "build_spec", lambda: spec)
    assert cov.main(["--plan", str(plan), "--check"]) == 1
    assert cov.main(["--plan", str(plan)]) == 0
    assert cov.main(["--plan", str(plan), "--check"]) == 0


# ---------------------------------------------------------------- the real plan and OpenAPI


@pytest.fixture(scope="module")
def live() -> tuple[list[cov.Row], list[Route]]:
    return cov.parse_plan(cov.PLAN.read_text("utf-8")), cov.live_routes(cov.build_spec())


def test_real_plan_parses_and_makes_no_false_claims(
    live: tuple[list[cov.Row], list[Route]],
) -> None:
    rows, routes = live
    assert len(rows) > 150
    assert sum(1 for r in rows if r.endpoints) > 140
    assert cov.false_claims(rows, routes) == []


def test_every_mapped_route_carries_the_plans_screens(
    live: tuple[list[cov.Row], list[Route]],
) -> None:
    rows, routes = live
    assert cov.screen_drift(rows, routes) == []
    tagged = [r for r in routes if r.screens]
    assert len(tagged) > 200
    by_label = {r.label: r.screens for r in routes}
    assert by_label["POST /orders/sales-orders/{sales_order_id}/shipments"] == ("SO-06",)
    assert "AI-06" in by_label["GET /ai/features"]


def test_screens_helper_validates_ids() -> None:
    assert screens("SHP-03", "PTY-03b", "SHP-03") == {"x-screens": ["PTY-03b", "SHP-03"]}
    with pytest.raises(ValueError, match="screen ids"):
        screens("shipments")
    with pytest.raises(ValueError, match="screen ids"):
        screens()


@pytest.mark.parametrize(
    "note",
    [
        "a plain note",
        "validated by the pack (ADR 0119), invalid ones 422",
        "(one) and (two)",
        "nested (a (b) c) remark",
    ],
)
def test_a_note_survives_regeneration_unchanged(note: str) -> None:
    # status_cell writes `<status> (<note>)`; reading it back must give the same note, or every
    # `make api-coverage` run wraps it in another pair of brackets.
    assert cov.parse_status(f"main ({note})") == ("main", note)


def test_brackets_left_by_earlier_runs_are_removed() -> None:
    assert cov.parse_status("main (((a note (with brackets))))") == (
        "main",
        "a note (with brackets)",
    )


@pytest.mark.parametrize(
    ("cell", "status", "note"),
    [
        ("main", "main", ""),
        ("change (add a diff)", "change", "add a diff"),
        ("main ((nested (ADR 0119); more))", "main", "nested (ADR 0119); more"),
        ("main (a) (b)", "main", "(a) (b)"),
        ("new (`/x` covers (part))", "new", "`/x` covers (part)"),
    ],
)
def test_status_notes_unwrap_their_outer_brackets_once(cell: str, status: str, note: str) -> None:
    """A note holding bracketed text keeps one pair of brackets however often it's rewritten."""
    assert cov.parse_status(cell) == (status, note)
