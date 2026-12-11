"""#654 tally purchase and payment vouchers (ADR 0732)."""

from __future__ import annotations

from app.core.copy.base import (
    TALLY_MAPPING_LABELS,
    TALLY_NARRATIONS,
    TALLY_SYNC_ERRORS,
    TALLY_SYNC_KIND_LABELS,
)

TALLY_SYNC_KIND_LABELS.update(
    {"purchase_voucher": "Purchase voucher", "payment_voucher": "Payment voucher"}
)
TALLY_MAPPING_LABELS.update(
    {
        "purchase_ledger": "purchase ledger",
        "expense_ledger": "expense ledger",
        "input_tax_ledger": "input tax ledger",
        "input_igst_ledger": "input IGST ledger",
        "input_cgst_ledger": "input CGST ledger",
        "input_sgst_ledger": "input SGST ledger",
        "supplier_group": "supplier group",
        "purchase_voucher_type": "purchase voucher type",
        "payment_voucher_type": "payment voucher type",
    }
)
TALLY_SYNC_ERRORS.update(
    {
        "supplier_gstin_missing": (
            "{supplier} has no GSTIN: add it to the supplier, or post this bill in Tally by hand."
        ),
        "gst_state_unknown": (
            "We can't tell which of your GSTINs bill {ref} belongs to: mark one GSTIN as primary "
            "under the entity's registrations, or set the delivery location on the bill's "
            "purchase order."
        ),
        "bill_not_synced": (
            "Supplier bill {ref} is dated before {date}, when Tally sync starts: post this "
            "payment in Tally by hand."
        ),
    }
)
TALLY_NARRATIONS.update(
    {
        "purchase": "Supplier bill {supplier_ref} of {bill_date} ({ref})",
        "payment": "Payment {ref} to {supplier}",
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
