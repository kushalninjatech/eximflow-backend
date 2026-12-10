"""#253 dashboards (ADR 0392)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

DASHBOARDS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that dashboard.",
    "team_not_allowed": "Only workspace admins can create or change team dashboards.",
    "default_not_allowed": "Only workspace admins can set or clear the default dashboard.",
    "default_needs_team": "Only a team dashboard can be the workspace default.",
    "unknown_report": "Widget {number} uses a report that isn't available here: {report}.",
    "report_not_allowed": "You can't add a widget on the {report} report: your role can't open it.",
    "widget_invalid": "Widget {number}: {problem}.",
    "kpi_needs_measure": "a KPI needs a measure",
    "chart_needs_fields": "a chart needs a measure, a grouping and a chart type",
    "unknown_measure": "{measure} isn't a number column of this report",
    "unknown_group": "{group} isn't a grouping of this report",
    "chart_kind_not_used": "only a chart has a chart type",
    "group_not_used": "a KPI has no grouping",
    "compare_not_used": "only a KPI compares with the previous period",
    "duplicate_widget_id": "two widgets share the id {widget_id}",
    "saved_view_mismatch": "Widget {number}: the saved view isn't a view of the {report} report.",
    "not_archived": "This dashboard isn't archived.",
    "audit_created": "Added dashboard {name}",
    "audit_updated": "Updated dashboard {name}",
    "audit_archived": "Archived dashboard {name}",
    "audit_restored": "Restored dashboard {name}",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
