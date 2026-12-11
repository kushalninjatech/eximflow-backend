"""#281 report schedule runs (RPT-15, ADR 0393 "Runs"): send on time and on demand, the run log."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, TIMER_KIND_LABELS

REPORT_SCHEDULE_RUNS: Final[dict[str, str]] = {
    "not_sendable": (
        "This schedule can't be sent now: it waits for approval, was rejected or is archived."
    ),
    "send_now_limited": (
        "This schedule was sent 5 times in the last hour. Try again in {minutes} min."
    ),
    "audit_run_sent": "Sent report schedule {name} to {count} recipient(s)",
    "audit_run_skipped": "Skipped report schedule {name}: the report had no rows",
    "audit_run_failed": "Report schedule {name} could not be sent ({error})",
    "audit_paused_no_access": (
        "Paused report schedule {name}: the person who made it can no longer open its report"
    ),
    "email_subject": "{name}",
    "email_summary": "Email the scheduled report {name} to {member}",
    "email_footer": "{report}, sent by EximFlow on {date}. The file is attached.",
}
EVENT_LINES.update(
    {
        "report_schedule.run_sent": "Scheduled report sent",
        "report_schedule.run_skipped": "Scheduled report skipped: no rows",
        "report_schedule.run_failed": "Scheduled report could not be sent",
    }
)
TIMER_KIND_LABELS.update({"report_schedule.run": "a scheduled report email"})

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
