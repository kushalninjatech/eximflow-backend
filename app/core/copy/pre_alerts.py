"""#86 import shipments: supplier pre-alerts (BM-90).

The word for an AI program never appears here."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

PRE_ALERTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that pre-alert on this shipment.",
    "not_import": "Pre-alerts are for import shipments. This shipment is not an import.",
    "unknown_document_type": "We don't know the document type {code}. Pick one from the list.",
    "unknown_supplier": "We couldn't find that supplier.",
    "dates": "The arrival date can't be before the departure date.",
    "task_title": "Get {document} from {supplier}",
    "task_supplier": "the supplier",
    "summary_recorded": "{ref}: supplier pre-alert recorded",
    "summary_updated": "{ref}: supplier pre-alert changed",
    "summary_archived": "{ref}: supplier pre-alert archived",
}
PRE_ALERT_EVENTS: Final[dict[str, str]] = {
    "shipment.pre_alert.recorded": "Supplier pre-alert recorded",
    "shipment.pre_alert.updated": "Supplier pre-alert changed",
    "shipment.pre_alert.archived": "Supplier pre-alert archived",
}
EVENT_LINES.update(PRE_ALERT_EVENTS)
SUBJECT_LABELS.update({"shipment_pre_alert": "Pre-alert"})

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
