"""EU: inward processing as a duty relief with a ledger (ADR 0126), not an incentive.

Checked 2026-12-02 against the consolidated Union Customs Code (Regulation (EU) No 952/2013, as of
12.12.2022) and Delegated Regulation (EU) 2015/2446 (as of 01.11.2026), from EUR-Lex / the EU
Publications Office:

- UCC art. 256(1): non-Union goods are processed without import duty, other charges or commercial
  policy measures. Art. 211(1)(a): an authorisation is needed; art. 211(4)(b)-(5): the economic
  conditions, presumed met unless there is evidence to the contrary (DA arts. 166-167).
- UCC art. 257(1)-(2): customs set the period for discharge in each authorisation; it runs from
  the date the goods are placed under the procedure and may be extended on justified application.
  So there is no fixed claim window: the person enters the deadline from the authorisation.
- DA art. 175: the bill of discharge goes to the supervising office within 30 days after the
  period for discharge ends (extendable to 60), unless the office waives it.
- UCC art. 214(1): the holder keeps appropriate records in a form customs approve.
- Regulation (EU) 2026/2108 (OJ 19.9.2026) replaces the UCC from 21 Sep 2027; inward processing
  continues (its arts. 158-159), and existing delegated and implementing acts apply until
  repealed. Revisit this module before that date.

Each claim is one ledger entry: an import placed under the procedure, discharged by re-export
(or another permitted end). P1 builds the ledger per authorisation on the hook in
`app/services/relief_ledger.py`.
"""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimStep,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
    ReliefTerms,
)
from app.packs.incentives import declaration_required, fact_required

UCC = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02013R0952-20221212"
UCC_DA = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02015R2446-20261101"
UCC_2026 = "https://eur-lex.europa.eu/eli/reg/2026/2108/oj"

AUTHORISATION = "authorisation_ref"

INWARD_PROCESSING = IncentiveProgram(
    "INWARD_PROCESSING",
    "Inward processing",
    TradeDirection.IMPORT,
    rules=(
        declaration_required("customs declaration placing the goods under inward processing"),
        fact_required(
            AUTHORISATION,
            "authorisation_missing",
            "Add the inward processing authorisation number.",
        ),
    ),
    declaration_fields=(AUTHORISATION,),
    kind=ProgrammeKind.RELIEF,
    sources=(UCC, UCC_DA, UCC_2026),
    relief=ReliefTerms(
        authorisation_label="Inward processing authorisation number",
        debit="Non-Union goods placed under inward processing: import duty, other charges and "
        "commercial policy measures suspended (UCC art. 256)",
        discharge="Processed products re-exported, or the goods placed under another permitted "
        "procedure, within the period for discharge set in the authorisation (UCC art. 257)",
        closing="Bill of discharge to the supervising customs office within 30 days after the "
        "period for discharge ends, extendable to 60, unless waived (Regulation 2015/2446 "
        "art. 175)",
        sources=(UCC, UCC_DA),
        authorisation_fact=AUTHORISATION,
    ),
    steps=(
        ClaimStep(
            "Hold an inward processing authorisation",
            "you",
            "From your customs authority (UCC art. 211); it sets the period for discharge.",
        ),
        ClaimStep(
            "Place the goods under the procedure",
            "your customs broker",
            "Customs declaration for inward processing; duty is suspended.",
        ),
        ClaimStep(
            "Keep inward processing records", "you", "In a form customs approve (UCC art. 214)."
        ),
        ClaimStep(
            "Discharge",
            "you",
            "Re-export the processed products (or another permitted end) within the period; "
            "ask for an extension before it ends (UCC art. 257(2)).",
        ),
        ClaimStep(
            "Bill of discharge",
            "you",
            "Within 30 days after the period for discharge ends (Regulation 2015/2446 art. 175).",
        ),
    ),
    records=(
        "Inward processing records in the approved form (UCC art. 214)",
        "Customs declarations placing the goods under the procedure and discharging it",
        "Bill of discharge, unless waived",
    ),
    notes=(
        "A relief, not a refund: duty is suspended, then discharged. Enter the claim deadline "
        "from the period for discharge in your authorisation.",
        "Regulation (EU) 2026/2108 replaces the Union Customs Code from 21 Sep 2027; inward "
        "processing continues.",
    ),
)

PARAMETERS = (
    PackParameter(
        key="ip_bill_of_discharge_days",
        label="Bill of discharge due after the period for discharge ends",
        value="30",
        unit="days (extendable to 60)",
        sources=(UCC_DA,),
        applies_to="inward processing (Regulation 2015/2446 art. 175)",
    ),
)
