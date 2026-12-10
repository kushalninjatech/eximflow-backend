"""#339 government files (ADR 0396)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

GOV_FILES: Final[dict[str, str]] = {
    "gov_file_kind_unknown": "There's no government file of that kind for this workspace.",
    "gov_file_wrong_direction": (
        "This kind of file goes the other way: generate upload files, import response files."
    ),
    "gov_file_kind_not_in_pack": (
        "Some records belong to a legal entity whose country doesn't use this file."
    ),
    "gov_file_inputs_incomplete": "Some records are missing data this file needs.",
    "gov_file_kind_not_supported": "EximFlow can't record what this response file holds yet.",
    "gov_file_unreadable": "We couldn't read this file: {detail}",
    "gov_file_too_large": "The file is larger than {limit_mb} MB.",
    "record_not_found": "We couldn't find one of these records.",
    "cancelled_invoice": "Cancelled invoices can't be filed.",
    "cancelled_shipment": "Cancelled shipments can't be filed.",
    "row_not_found": "No invoice with this number.",
    "row_conflict": ("This invoice already has a different reference. Change it on the invoice."),
    "row_locked": "This invoice can't take a reference any more. Change it on the invoice.",
    "row_already_recorded": "This reference is already on the invoice.",
    "row_no_identifier": "The row doesn't give an invoice number.",
    "row_no_reference": "The row doesn't give a reference.",
    "row_invalid": "The reference in this row isn't valid.",
    "reason_empty": "the file is empty",
    "reason_too_many_rows": "it has more than {limit} rows",
    "reason_unreadable": "it isn't in this file's format",
    "reason_too_large": "it is larger than {limit_mb} MB",
    "reason_too_many_columns": "it has more than {limit} columns",
    "reason_unsupported_type": "upload a CSV or XLSX file",
    "row_other_kind": "This invoice's country reads this file differently.",
    "lines_not_reconciled": "The lines don't match the invoice.",
    "lines_shared": (
        "The shipment or order has other invoices, so its lines aren't this invoice's lines."
    ),
    "lines_currency": "The lines are in {lines} but the invoice is in {invoice}.",
    "lines_total": "The lines add up to {lines} but the invoice total is {invoice}.",
    "lines_no_value": "Some lines have no value, so they can't be checked against the total.",
    "generated": "{name} drafted for {count} records",
    "imported": "{name} imported: {applied} applied, {problems} with problems",
    # --- #340 checking the portal's document against the invoice
    "row_not_invoice": "The portal registered this number as another kind of document.",
    "row_other_seller": "The portal registered this document for a seller tax id this invoice's "
    "company doesn't hold.",
    "row_other_date": "The portal registered this number with a different date from the invoice.",
}
GOV_FILE_EVENTS: Final[dict[str, str]] = {
    "gov_file.generated": "Government file drafted",
    "gov_file.imported": "Government response file imported",
}
