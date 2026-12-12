"""#892 report schedule runs for dashboard targets (RPT-15, ADR 0393 "Dashboard targets")."""

from __future__ import annotations

from typing import Final

REPORT_SCHEDULE_DASHBOARDS: Final[dict[str, str]] = {
    "about_dashboard": "Dashboard",
    "about_generated": "Generated",
    "about_for": "Generated for",
    "about_not_included": "Not included",
    "hidden_for_owner": "hidden for the schedule's owner",
    "view_gone": "its saved view is gone",
    "report_unavailable": "the report is no longer available",
    "over_widget_limit": "only the first 20 widgets are included",
    "audit_run_failed_dashboard": (
        "Report schedule {name} could not be sent: its dashboard is not available to the person"
        " who made it ({error})"
    ),
}
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
