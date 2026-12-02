"""United Arab Emirates: pack framework v2 facts (ADR 0230), verified ones only (Standard pack
today; Deep from G2). Source: docs/product/research/global/middle-east-africa.md (AE rows)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from app.packs.facts import Destination, EInvoicePhase, EInvoiceScheme, Residency, verified

E_INVOICE: Final = (
    EInvoiceScheme(
        code="UAE_E_INVOICE",
        name="Electronic invoicing system",
        issued_through="An Accredited Service Provider (ASP)",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        phases=(
            EInvoicePhase(
                starts=date(2027, 1, 1),
                scope=(
                    "Businesses with revenue of AED 50 million or more (Accredited Service "
                    "Provider appointed by 31 Jul 2026)"
                ),
                threshold=Decimal("50000000"),
                currency="AED",
            ),
            EInvoicePhase(
                starts=date(2027, 7, 1),
                scope=(
                    "Businesses with revenue below AED 50 million (Accredited Service Provider "
                    "appointed by 31 Mar 2027)"
                ),
            ),
            EInvoicePhase(starts=date(2027, 10, 1), scope="Government entities"),
        ),
        notes=(
            "Ministerial Decisions 243 and 244 of 2025: every business transaction of a person "
            "doing business in the State, exports included; voluntary use and a pilot from "
            "1 Jul 2026.",
            "Excluded: sovereign government activity, airline passenger tickets and EMDs, airline "
            "air waybills (for 24 months), and exempt or zero-rated financial services; B2C-only "
            "businesses wait for a later decision.",
        ),
        provenance=verified(
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-no.-243-of-2025-on-the-Electronic-Invoicing-System.pdf",
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-No.-244-of-2025-on-the-Implementation-of-the-Electronic-Invoicing-System.pdf",
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("me-1",))
