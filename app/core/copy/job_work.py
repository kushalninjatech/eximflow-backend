"""#301 job work (ADR 0414)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import MOVEMENT_LABELS, SUBJECT_LABELS, TIMER_KIND_LABELS
from app.core.copy.service_bills import COST_CATEGORY_LABELS

JOB_WORK: Final[dict[str, str]] = {
    "order_not_found": "We couldn't find that job work order.",
    "job_worker_not_found": "We couldn't find that job worker in this workspace.",
    "party_role_mismatch": (
        "{name} isn't a supplier: add the supplier role to send them material for job work."
    ),
    "product_not_found": "We couldn't find that product in this workspace.",
    "sales_order_not_found": "We couldn't find that sales order in this workspace.",
    "currency_invalid": "Choose an ISO 4217 currency for the job work charge.",
    "amount_precision": "The charge has more decimals than {currency} allows.",
    "charge_incomplete": "Give the charge's amount, basis and currency together.",
    "unit_not_convertible": "{unit} can't be converted to the product's unit {product_unit}.",
    "not_editable": "This job work order is {status} and its terms can't be changed any more.",
    "not_issuable": "No more material can be sent on a job work order that is {status}.",
    "not_receivable": "A job work order that is {status} can't take receipts.",
    "not_linkable": "Bills can't be linked to a cancelled job work order.",
    "not_unlinkable": "Bills can't be unlinked from a cancelled job work order.",
    "material_open": (
        "Material is still at the job worker ({open}): receive it back, or record it as scrap or"
        " loss, before completing."
    ),
    "transition_not_allowed": "A job work order that is {status} can't be moved to {to}.",
    "no_issues": "Send material first: this order has nothing issued yet.",
    "open_issues": (
        "Material is still at the job worker ({open}): receive it back before cancelling."
    ),
    "reason_required": "Say why you are cancelling this job work order.",
    "future_date": "The date can't be in the future.",
    "lot_not_found": "We couldn't find that lot.",
    "lot_product_mismatch": "Lot {ref} holds another product.",
    "lot_entity_mismatch": (
        "Lot {ref} belongs to another legal entity: send material from this order's entity."
    ),
    "lot_insufficient": "Lot {ref} has only {available} {unit} free.",
    "issue_not_found": "That issue isn't on this job work order.",
    "issue_balance_exceeded": (
        "Only {open} {unit} of the material sent on {issued_on} is still at the job worker;"
        " this receipt settles {asked} {unit}."
    ),
    "output_product_mismatch": "Output lines receive the order's output product, {product}.",
    "returned_product_mismatch": (
        "Returned material is the product that was sent: the issue sent {product}."
    ),
    "returned_quantity_mismatch": (
        "Returned material of {quantity} {unit} must settle the same quantity of its issues."
    ),
    "location_required": (
        "Choose where the received goods go: the material sent wasn't from a warehouse lot."
    ),
    "bill_not_found": "We couldn't find that bill.",
    "bill_not_service": "Only service bills can be linked to a job work order.",
    "bill_supplier_mismatch": "That bill isn't from this order's job worker.",
    "bill_cancelled": "A cancelled bill can't be linked.",
    "bill_not_linked": "That bill isn't linked to this job work order.",
    "created": "Job work order {ref} created for {worker}",
    "updated": "Job work order {ref} updated",
    "issued": "{quantity} {unit} sent to the job worker on {ref}",
    "received": "Receipt recorded on job work order {ref} ({lines} lines)",
    "status_changed": "Job work order {ref} moved from {status} to {to}",
    "bill_linked": "Bill {bill} linked to job work order {ref}",
    "bill_unlinked": "Bill {bill} unlinked from job work order {ref}",
    "lot_reason": "Received from job work",
    "lot_notes": "From job work order {ref}",
    "issue_reason": "Sent for job work",
    "loss_warn": "Loss {pct}% is above the allowed {allowed}%",
    "loss_warn_units": "Loss is above the allowed {allowed}% for {materials}",
    "return_due_what": "material sent on {issued_on} ({open} {unit} still out)",
    "return_due_when": "is due back in {days} days ({date})",
    "return_due_today": "is due back today ({date})",
    "return_overdue_when": "was due back on {date}",
    "return_due_detail": (
        "Job work order {ref}: {open} {unit} of {product} sent to {worker} is due back by {date}."
        " Receive it, or record what was used."
    ),
}
JOB_WORK_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "issued": "Material sent",
    "in_process": "In process",
    "partly_received": "Partly received",
    "completed": "Completed",
    "cancelled": "Cancelled",
}
JOB_WORK_LINE_KIND_LABELS: Final[dict[str, str]] = {
    "output": "Processed goods",
    "scrap": "Scrap",
    "returned_material": "Returned material",
}
JOB_WORK_GOODS_CLASS_LABELS: Final[dict[str, str]] = {
    "input": "Inputs",
    "capital_goods": "Capital goods",
}
JOB_WORK_EVENTS: Final[dict[str, str]] = {
    "job_work.created": "Job work order created",
    "job_work.updated": "Job work order updated",
    "job_work.material_issued": "Material sent to the job worker",
    "job_work.received": "Goods received from the job worker",
    "job_work.issued": "Material sent",
    "job_work.in_process": "Processing started",
    "job_work.partly_received": "Partly received",
    "job_work.completed": "Job work completed",
    "job_work.cancelled": "Job work order cancelled",
    "job_work.bill_linked": "Bill linked",
    "job_work.bill_unlinked": "Bill unlinked",
    "job_work.return_due": "Material due back from the job worker",
}
SUBJECT_LABELS.update({"job_work_order": "Job work order"})
MOVEMENT_LABELS.update({"issue_job_work": "Sent for job work"})
COST_CATEGORY_LABELS.update({"processing": "Processing (job work)"})
TIMER_KIND_LABELS.update({"job_work.return_due": "material due back from a job worker"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
