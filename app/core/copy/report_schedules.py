"""#264 report schedules (RPT-15, ADR 0393)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import ACTION_LABELS, EVENT_LINES, SUBJECT_LABELS

ACTION_LABELS.update(
    {"approve_report_schedule": "Approve a scheduled report to outside recipients"}
)
REPORT_SCHEDULES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that report schedule.",
    "unknown_report": "The report {report} isn't available in this workspace.",
    "dashboard_not_found": "We couldn't find that dashboard.",
    "target_not_readable": "You can't schedule {target}: you can't open it.",
    "saved_view_mismatch": "The saved view isn't a view of the {report} report.",
    "format_not_supported": "A dashboard can be sent as Excel or PDF, not CSV.",
    "cadence_invalid": "Check the schedule's timing: {problem}",
    "recipient_not_member": "One recipient isn't an active member of this workspace.",
    "recipient_needs_address": "Give each recipient a member or an email address.",
    "duplicate_recipient": "{email} is listed twice.",
    "change_not_allowed": "Only the person who made this schedule, or a workspace admin, can change it.",
    "schedule_rejected": (
        "This schedule's outside recipients were rejected. Change them to ask for approval again."
    ),
    "not_active": "Only an active schedule can be paused.",
    "not_paused": "Only a paused schedule can be resumed.",
    "not_archived": "This schedule isn't archived.",
    "schedule_changed": (
        "This schedule changed after the approval was asked for. Decide its newer approval instead."
    ),
    "approval_summary": "Email {target} {cadence} to {emails}",
    "approval_trigger": "{name} scheduled {target} to be emailed {cadence}.",
    "approval_reasoning": (
        "Outside recipients: {emails}. Format: {format}. Once approved, every run of this "
        "schedule goes to these addresses with no new approval, until its report, format, "
        "outside recipients, subject or message change."
    ),
    "approval_if_approved": (
        "The schedule becomes active and the report is emailed on its schedule to the "
        "recipients listed."
    ),
    "superseded": "The schedule changed; a new approval was asked for.",
    "no_longer_needed": "The schedule no longer has outside recipients.",
    "target_report": "the {report} report",
    "target_dashboard": "the {dashboard} dashboard",
    "target_dashboard_other": "another member's personal dashboard",
    "cadence_daily": "daily at {time} ({timezone})",
    "cadence_weekly": "every {days} at {time} ({timezone})",
    "cadence_monthly": "monthly on day {day} at {time} ({timezone})",
    "cadence_month_end": "monthly on the last day at {time} ({timezone})",
    "audit_created": "Added report schedule {name}",
    "audit_updated": "Updated report schedule {name}",
    "audit_paused": "Paused report schedule {name}",
    "audit_resumed": "Resumed report schedule {name}",
    "audit_archived": "Archived report schedule {name}",
    "audit_restored": "Restored report schedule {name}",
    "audit_approved": "Approved outside recipients of report schedule {name}",
    "audit_rejected": "Rejected outside recipients of report schedule {name}",
}
REPORT_SCHEDULE_WEEKDAYS: Final[dict[int, str]] = {
    1: "Mon",
    2: "Tue",
    3: "Wed",
    4: "Thu",
    5: "Fri",
    6: "Sat",
    7: "Sun",
}
EVENT_LINES.update(
    {
        "report_schedule.created": "Report schedule added",
        "report_schedule.updated": "Report schedule changed",
        "report_schedule.paused": "Report schedule paused",
        "report_schedule.resumed": "Report schedule resumed",
        "report_schedule.archived": "Report schedule archived",
        "report_schedule.restored": "Report schedule restored",
        "report_schedule.approved": "Report schedule's outside recipients approved",
        "report_schedule.rejected": "Report schedule's outside recipients rejected",
    }
)
SUBJECT_LABELS.update({"report_schedule": "Report schedule"})
