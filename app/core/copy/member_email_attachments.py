"""#890 member email attachments: the send-time refusals of a report schedule run email."""

from __future__ import annotations

from app.core.copy.base import OUTBOX_ERRORS

OUTBOX_ERRORS.update(
    {
        "report_schedule_archived": "Not sent: the report schedule was archived.",
        "attachment_not_allowed": "Not sent: the attached file doesn't belong to this email.",
    }
)


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
