"""#647 checklist check (ADR 0720)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import CUSTOMS

CUSTOMS.update(
    {
        "checklist_reading": (
            "This checklist is still being read. Compare it once the reading has finished."
        ),
        "finding_not_found": "That difference isn't part of this checklist version.",
        "finding_not_decidable": (
            "Only differences (blocking or worth a check) take a decision; this field agrees or "
            "has nothing to compare."
        ),
        "checklist_blocking_differences": (
            "{count} blocking difference(s) are still open. Decide each one (the broker is right, "
            "or not important) or return the checklist to the broker."
        ),
        "checklist_compared": (
            "{ref}: customs checklist version {version} compared with our records: "
            "{blocking} blocking, {check} worth a check"
        ),
        "finding_decided": "{ref}: checklist version {version}, {field}: {decision}",
        "line_item": "Item {n}",
        "line_item_field": "Item {n}: {field}",
        "checklist_row": "Checklist item {n} (not in our records)",
    }
)
CUSTOMS_CHECK_DECISIONS: Final[dict[str, str]] = {
    "ask_broker": "ask the broker to correct it",
    "broker_right": "the broker is right",
    "dismissed": "not important",
}
CUSTOMS_CHECK_FIELDS: Final[dict[str, str]] = {
    "invoice.number": "Invoice number",
    "invoice.date": "Invoice date",
    "invoice.currency": "Invoice currency",
    "invoice.amount": "Invoice value",
    "incoterm": "Incoterm",
    "buyer.name": "Buyer",
    "transport.pol": "Port of loading",
    "transport.pod": "Port of discharge",
    "goods.destination_country": "Country of destination",
    "goods.hs_code": "HS code",
    "goods.packages_count": "Packages",
    "goods.net_weight_kg": "Net weight (kg)",
    "goods.gross_weight_kg": "Gross weight (kg)",
    "goods.marks": "Marks and numbers",
    "customs.exchange_rate": "Exchange rate",
    "customs.value": "Declared value (FOB)",
    "shipper.customs_id": "IEC",
    "shipper.tax_id": "GSTIN",
    "shipper.bank_code": "AD code",
    "customs.export_tax_basis": "IGST basis (LUT)",
    "customs.duty_remission_claimed": "RoDTEP declared",
    "customs.exporter_declaration": "Exporter's declaration",
    "line.hs_code": "HS code",
    "line.quantity": "Quantity",
    "line.amount": "Value",
    "line": "Item",
}
