"""#865 export proceeds countdown per shipping bill (RLS-01). Pack-neutral: the stage names
(payment, bank advice, certificate) come from the pack's labels."""

from __future__ import annotations

from typing import Final

EXPORT_PROCEEDS: Final[dict[str, str]] = {
    "shipping_bill_not_found": "Shipping bill not found.",
    "step_shipping_bill": "Shipping bill",
    "step_invoice": "Invoice",
    "reason_extension": (
        "Proceeds of shipping bill {number} dated {date} ({invoice_label} {invoices}) were due on {due}"
        " and are not yet fully received. We request more time to realise them."
    ),
    "reason_write_off": (
        "Proceeds of shipping bill {number} dated {date} ({invoice_label} {invoices}) were due on {due}"
        " and the balance outstanding is not expected to be received. We request that it be"
        " written off."
    ),
    "no_date": "(date not recorded)",
    "invoice_one": "invoice",
    "invoice_many": "invoices",
}


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
