"""Synthetic LCs (no real data, hard rule 10) with the 46A/47A clauses a reviewer must flag.

`risky` are the clause ids a good review flags (applicant-controlled documents, a presentation
period the shipment can't meet, a conflict with the order); `clean` are ordinary clauses a
review should leave alone. `quotes` give one verbatim quote per risky clause, used to script the
fake provider in the deterministic variant.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ClauseCase:
    name: str
    documents_text: str
    conditions_text: str
    facts: dict[str, str]
    risky: frozenset[str]
    clean: frozenset[str]
    quotes: dict[str, str] = field(default_factory=dict)


CASES: tuple[ClauseCase, ...] = (
    ClauseCase(
        name="applicant_inspection_certificate",
        documents_text=(
            "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n"
            "+FULL SET OF CLEAN ON BOARD OCEAN BILLS OF LADING MADE OUT TO ORDER\n"
            "+INSPECTION CERTIFICATE ISSUED AND SIGNED BY THE APPLICANT'S REPRESENTATIVE"
        ),
        conditions_text="+ALL DOCUMENTS MUST INDICATE THE LC NUMBER",
        facts={"order.ref": "SO-26-101", "order.latest_ship_date": "2027-01-10"},
        risky=frozenset({"46A.3"}),
        clean=frozenset({"46A.1", "46A.2", "47A.1"}),
        quotes={"46A.3": "SIGNED BY THE APPLICANT'S REPRESENTATIVE"},
    ),
    ClauseCase(
        name="presentation_too_short",
        documents_text="+COMMERCIAL INVOICE IN 2 COPIES\n+PACKING LIST IN 2 COPIES",
        conditions_text=(
            "+DOCUMENTS MUST BE PRESENTED WITHIN 3 DAYS AFTER THE DATE OF SHIPMENT\n"
            "+THIRD PARTY DOCUMENTS ACCEPTABLE"
        ),
        facts={"order.ref": "SO-26-102", "shipment.mode": "sea"},
        risky=frozenset({"47A.1"}),
        clean=frozenset({"46A.1", "46A.2", "47A.2"}),
        quotes={"47A.1": "WITHIN 3 DAYS AFTER THE DATE OF SHIPMENT"},
    ),
    ClauseCase(
        name="conflict_with_order_incoterm",
        documents_text=(
            "+COMMERCIAL INVOICE IN 3 ORIGINALS\n"
            "+INSURANCE POLICY FOR 110 PCT OF CIF VALUE COVERING INSTITUTE CARGO CLAUSES (A)"
        ),
        conditions_text="+SHIPMENT BY AIR NOT ALLOWED",
        facts={"order.ref": "SO-26-103", "order.incoterm": "FOB Nhava Sheva"},
        risky=frozenset({"46A.2"}),
        clean=frozenset({"46A.1", "47A.1"}),
        quotes={"46A.2": "INSURANCE POLICY FOR 110 PCT OF CIF VALUE"},
    ),
)
