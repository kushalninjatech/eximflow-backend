# 0392 · Dashboards: saved sets of report widgets, personal or shared

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0109-0111 (reports, saved report views), 0074 (archive, not delete), 0123 (owner dashboard)
- Screens: RPT-01, RPT-15 · Build Map: BM-173

## Context

People want to keep a set of report widgets (a KPI, a chart, a table) together and open it again:
"Monday review", "Overdue by buyer". A dashboard is only a definition. Each widget's numbers come
from the report engine (`GET /reports/{key}`), which the frontend calls once per widget, so the
numbers can never disagree with the report they come from.

## Decision

1. **Table `dashboards`** (RLS, versioned, archivable): name, description, scope (`user` | `team`,
   the scope of saved views), owner (set exactly for `user`), `is_default`, and the widgets as one
   JSONB array edited as a unit. Widgets are sent whole on every update; a widget keeps its id when
   the client sends it, and on create every widget gets a new id.
2. **Visibility** is the rule of saved views: a `user` dashboard is seen by its owner only (another
   member, an admin included, gets 404); a `team` dashboard by every member with `trade:read`.
3. **Who changes what.** Anyone with `trade:read` manages their own dashboards. Creating or
   changing a team dashboard, and setting or clearing the default, needs `settings:manage`
   (403 `team_dashboard_not_allowed` / `default_not_allowed`). Only a team dashboard can be the
   default (422 `default_needs_team`). Restoring a dashboard that is not archived is 409.
   `include_archived` on the list needs `records:archived` (admins), as everywhere; a member gets
   an archived personal dashboard back by id (restore).
4. **One default.** A partial unique index allows one live default per workspace. Setting it locks
   and clears the previous default in the same transaction (the cleared one is audited and
   versioned). Archiving a dashboard clears its default flag; restoring does not bring it back, so
   a restore can never collide with a newer default.
5. **Widget validation** uses the report catalogue as the writer sees it (pack labels, columns the
   role may not see removed): `report_key` must be a report the workspace's pack offers (422
   `unknown_report`) and one the writer's role can open (403 `report_not_allowed`); `measure` a
   numeric column (money, quantity, integer, rate, percent); `group_by` a group of the report;
   `filters` are checked by the engine's own `parse_filters` (its codes, plus `widget_index`);
   `saved_view_id` a live view of that report the writer can see (422 `saved_view_mismatch`). A KPI
   needs a measure and no grouping; a chart a measure, a grouping and a chart type; a table may
   have a grouping; only a KPI compares with the previous period. Errors name the widget
   (`details.widget_index`, 0-based). Chart types are the frontend's `ChartKind` values.
6. **Hidden for your role.** On every read the server marks a widget `unavailable: true` when the
   reader cannot open its report, or cannot see its measure, grouping or a filter (a viewer
   without `finance:read` on a receivable amount). It is still returned, so the layout holds; the
   frontend shows "Hidden for your role" and does not query it.
7. **Concurrency and audit.** `If-Match` on PATCH, DELETE and restore (status before version:
   an archived dashboard answers 409 before 412); `Idempotency-Key` on POST; every write is
   audited with field changes and emits `dashboard.created|updated|archived|restored`.
8. **Routes** are appended to the dashboards router after `/dashboards/owner`; `dashboard_id` is a
   UUID, so `owner` keeps resolving to the owner dashboard.

## Consequences

- No widget data endpoint, sharing links or schedules here; schedules target a dashboard by id.
- Widgets are not individually addressable; a concurrent edit of two widgets is a 412 for the
  second writer, who reloads.
- A widget whose report a member's role cannot open stays in a shared dashboard for everyone else.
