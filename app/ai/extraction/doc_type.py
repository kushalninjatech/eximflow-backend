"""Deterministic document-type features (hard rule 6: rules before models).

The title zone of the first page (its first lines) names most trade documents outright
("BILL OF LADING", "PACKING LIST", "CERTIFICATE OF ANALYSIS"). A phrase in the title zone weighs
three times one further down. The features decide only when one type clearly wins; otherwise the
`document_type` reader decides. Pure; no model, no database.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

TITLE_LINES = 8
TITLE_WEIGHT = 3
BODY_WEIGHT = 1
MIN_SCORE = TITLE_WEIGHT  # at least one title-zone hit
DOMINANCE = 2  # the winner must score at least twice the runner-up
FEATURE_CONFIDENCE = 0.95

# (type code, phrases). Order matters only for documentation; scoring is by weight.
PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("BL_DRAFT", ("DRAFT BILL OF LADING", "BILL OF LADING DRAFT", "B/L DRAFT", "DRAFT B/L")),
    ("BL", ("BILL OF LADING", "OCEAN BILL OF LADING")),
    ("SWB", ("SEA WAYBILL", "SEAWAY BILL", "SEA WAY BILL")),
    ("AWB", ("AIR WAYBILL", "AIRWAY BILL")),
    ("CMR", ("CMR", "CONSIGNMENT NOTE")),
    ("PI", ("PROFORMA INVOICE", "PRO FORMA INVOICE", "PRO-FORMA INVOICE")),
    ("CI", ("COMMERCIAL INVOICE", "EXPORT INVOICE")),
    ("PL", ("PACKING LIST", "PACKING SLIP")),
    ("PO", ("PURCHASE ORDER",)),
    ("BKG", ("BOOKING CONFIRMATION", "BOOKING ACKNOWLEDGEMENT", "BOOKING NOTE")),
    ("SI", ("SHIPPING INSTRUCTIONS", "SHIPPING INSTRUCTION")),
    ("VGM", ("VERIFIED GROSS MASS", "VGM DECLARATION")),
    ("ARRIVAL_NOTICE", ("ARRIVAL NOTICE", "NOTICE OF ARRIVAL")),
    ("DO", ("DELIVERY ORDER",)),
    ("FREIGHT_INV", ("FREIGHT INVOICE",)),
    ("COO_PREF", ("PREFERENTIAL CERTIFICATE OF ORIGIN", "EUR.1", "FORM A")),
    ("COO", ("CERTIFICATE OF ORIGIN",)),
    ("HEALTH", ("HEALTH CERTIFICATE", "VETERINARY CERTIFICATE")),
    ("PHYTO", ("PHYTOSANITARY CERTIFICATE",)),
    ("FUMIG", ("FUMIGATION CERTIFICATE",)),
    ("NONRAD", ("NON-RADIATION CERTIFICATE", "NON RADIATION CERTIFICATE")),
    ("DGD", ("DANGEROUS GOODS DECLARATION", "MULTIMODAL DANGEROUS GOODS FORM")),
    ("SDS", ("SAFETY DATA SHEET", "MATERIAL SAFETY DATA SHEET")),
    ("COA", ("CERTIFICATE OF ANALYSIS",)),
    ("INSP", ("INSPECTION CERTIFICATE",)),
    ("INS", ("INSURANCE CERTIFICATE", "INSURANCE POLICY", "CERTIFICATE OF INSURANCE")),
    ("LC_AMD", ("MT707", "MT 707")),
    ("LC", ("MT700", "MT 700", "DOCUMENTARY CREDIT")),
    ("DRAFT", ("BILL OF EXCHANGE",)),
    ("BC", ("BENEFICIARY CERTIFICATE", "BENEFICIARY'S CERTIFICATE")),
    ("PAYMENT_ADVICE", ("PAYMENT ADVICE", "REMITTANCE ADVICE", "CREDIT ADVICE")),
    # --- #179 AI twins base: the types the twins read (registry rows in migration 0324). KYC
    # papers, supplier and vendor bills and product certificates have no title phrase specific
    # enough to decide on; the `document_type` reader decides those.
    ("SPEC", ("PRODUCT SPECIFICATION", "TECHNICAL SPECIFICATION", "SPECIFICATION SHEET")),
    ("DEAL_CONFIRMATION", ("DEAL CONFIRMATION", "FORWARD CONTRACT CONFIRMATION")),
    (
        "GUARANTEE",
        ("BANK GUARANTEE", "PERFORMANCE GUARANTEE", "ADVANCE PAYMENT GUARANTEE", "BID BOND"),
    ),
    ("BANK_DISCREPANCY", ("DISCREPANCY NOTICE", "NOTICE OF REFUSAL", "ADVICE OF DISCREPANCY")),
    (
        "INSURER_LIMIT",
        ("CREDIT LIMIT DECISION", "CREDIT LIMIT APPROVAL", "CREDIT LIMIT ENDORSEMENT"),
    ),
)
# A longer phrase that contains a shorter one suppresses the shorter type on the same line
# ("DRAFT BILL OF LADING" is not also a "BILL OF LADING").
_COMPILED: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (code, phrase, re.compile(r"(?<![A-Z0-9])" + re.escape(phrase) + r"(?![A-Z0-9])"))
    for code, phrases in PHRASES
    for phrase in phrases
)
# SWIFT MT700 block-4 tags without the title line.
_MT700_TAGS = (":20:", ":31D:", ":32B:", ":40A:")

# Types that are the same document family: a declared type in a family never conflicts with a
# detected type of the same family.
FAMILIES: tuple[frozenset[str], ...] = (
    frozenset({"BL", "BL_DRAFT", "SWB"}),
    frozenset({"COO", "COO_PREF"}),
    frozenset({"LC", "LC_AMD"}),
)


@dataclass(frozen=True, slots=True)
class TypeFeatures:
    scores: dict[str, int]
    best: str | None
    confidence: float  # FEATURE_CONFIDENCE when decided, else 0
    matched: tuple[str, ...]  # phrases that matched, for the run record

    @property
    def decided(self) -> bool:
        return self.best is not None


def _line_hits(line: str) -> list[tuple[str, str]]:
    upper = " ".join(line.upper().split())
    hits = [(code, phrase) for code, phrase, rx in _COMPILED if rx.search(upper)]
    longest = [
        (code, phrase)
        for code, phrase in hits
        if not any(phrase != other and phrase in other for _, other in hits)
    ]
    return longest


def detect_type(first_page_lines: Sequence[str]) -> TypeFeatures:
    scores: dict[str, int] = {}
    matched: list[str] = []
    for n, line in enumerate(first_page_lines):
        weight = TITLE_WEIGHT if n < TITLE_LINES else BODY_WEIGHT
        for code, phrase in _line_hits(line):
            scores[code] = scores.get(code, 0) + weight
            matched.append(phrase)
    joined = "\n".join(first_page_lines)
    if sum(tag in joined for tag in _MT700_TAGS) >= 3:
        scores["LC"] = scores.get("LC", 0) + TITLE_WEIGHT
        matched.append("MT700 tags")
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best: str | None = None
    if ranked and ranked[0][1] >= MIN_SCORE:
        runner_up = ranked[1][1] if len(ranked) > 1 else 0
        if ranked[0][1] >= DOMINANCE * runner_up and ranked[0][1] > runner_up:
            best = ranked[0][0]
    return TypeFeatures(
        scores=scores,
        best=best,
        confidence=FEATURE_CONFIDENCE if best else 0.0,
        matched=tuple(dict.fromkeys(matched)),
    )


def same_family(a: str, b: str) -> bool:
    return a == b or any(a in f and b in f for f in FAMILIES)
