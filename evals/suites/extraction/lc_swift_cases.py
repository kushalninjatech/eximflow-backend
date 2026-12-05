"""Synthetic MT700 letters of credit printed as PDFs, for reading into SWIFT text (#56).

Each case has the lines of the printed LC, the tags a correct reader returns (value as SWIFT text,
the quote as printed, its page) and the typed fields the MT700 parser must give for the assembled
text. The normal test run scripts the fake provider from these. They are not yet wired into the
extraction eval runner, so no live-model run uses them. All names and numbers are invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from tests.synthetic_documents import pdf


@dataclass(frozen=True)
class LcSwiftCase:
    name: str
    lines: tuple[str, ...]
    tags: tuple[dict[str, Any], ...]
    lc_number: str
    expiry: date
    expiry_place: str
    currency: str
    amount: Decimal
    latest_shipment: date

    def pdf(self) -> bytes:
        return pdf([self.lines])

    def reading(self, **overrides: dict[str, Any]) -> dict[str, Any]:
        """The scripted model output; `overrides` replace fields of tags by tag number."""
        tags = [{**t, **overrides.get(str(t["tag"]), {})} for t in self.tags]
        return {"message_type": "MT700", "tags": tags}


def _tag(tag: str, value: str, quote: str, confidence: float = 0.95) -> dict[str, Any]:
    return {"tag": tag, "value": value, "quote": quote, "page": 1, "confidence": confidence}


HANSA = LcSwiftCase(
    name="hansa",
    lines=(
        "DOCUMENTARY CREDIT",
        "Credit No: HHB/DC/26/11872",
        "Date of issue: 261101",
        "Expiry: 270215 HAMBURG",
        "Amount: EUR 86,400.00",
        "Tolerance: 5/5",
        "Latest shipment: 261215",
        "Partial shipments: NOT ALLOWED",
        "Goods: 20 MT SYNTHETIC ACETONE CIF HAMBURG",
        "Documents: SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS",
    ),
    tags=(
        _tag("20", "HHB/DC/26/11872", "Credit No: HHB/DC/26/11872"),
        _tag("31C", "261101", "Date of issue: 261101"),
        _tag("31D", "270215HAMBURG", "Expiry: 270215 HAMBURG"),
        _tag("32B", "EUR86400,00", "Amount: EUR 86,400.00"),
        _tag("39A", "5/5", "Tolerance: 5/5"),
        _tag("44C", "261215", "Latest shipment: 261215"),
        _tag("43P", "NOT ALLOWED", "Partial shipments: NOT ALLOWED"),
        _tag("45A", "20 MT SYNTHETIC ACETONE\nCIF HAMBURG", "20 MT SYNTHETIC ACETONE CIF HAMBURG"),
        _tag("46A", "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS", "SIGNED COMMERCIAL INVOICE IN 3"),
    ),
    lc_number="HHB/DC/26/11872",
    expiry=date(2027, 2, 15),
    expiry_place="HAMBURG",
    currency="EUR",
    amount=Decimal("86400.00"),
    latest_shipment=date(2026, 12, 15),
)

LC_CASES: tuple[LcSwiftCase, ...] = (HANSA,)
