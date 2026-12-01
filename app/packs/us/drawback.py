"""United States: duty drawback (19 USC 1313; 19 CFR Part 190), for the refund tracker (ADR 0126).

Checked 2026-12-02 against the statute (law.cornell.edu, U.S. Code), the eCFR (19 CFR Part 190,
current to 2026-11-27), the TFTEA final rule (83 FR 64942) and CBP's "Drawback in ACE" page:

- Claim types: 19 USC 1313(a) manufacturing, direct identification; (b) manufacturing,
  substitution; (c) rejected merchandise; (j)(1) unused merchandise, direct identification;
  (j)(2) unused merchandise, substitution; (p) finished petroleum derivatives.
- Window: a drawback entry is filed "not later than 5 years after the date on which merchandise on
  which drawback is claimed was imported"; claims not completed in 5 years are abandoned
  (1313(r)(1); 19 CFR 190.51(e)(1)).
- Unused (j)(1) and rejected (c) merchandise must be exported within 5 years of importation.
- Refund: generally 99 % of the duties, taxes and fees paid (1313(l)(2)(B)-(C); 190.51(b)(1)).
- Claims are filed electronically in ACE only since 24 Feb 2019 (CBP; 83 FR 64942); CBP Form 7553
  (notice of intent to export) at least 5 working days before export unless waived (190.35(a)).
- A claim not liquidated within 1 year is deemed liquidated as claimed (19 USC 1504(a)(2)(A)).
- Records are kept until the 3rd anniversary of the claim's liquidation (19 USC 1508(c)(2);
  19 CFR 190.15).

Nothing is filed for the tenant: the customs broker files the claim in ACE (hard rule 9).
"""

from __future__ import annotations

from app.packs.base import (
    ClaimStep,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
)
from app.packs.incentives import (
    date_fact_required,
    declaration_required,
    exported_within,
    fact_required,
)

USC_1313 = "https://www.law.cornell.edu/uscode/text/19/1313"
USC_1504 = "https://www.law.cornell.edu/uscode/text/19/1504"
USC_1508 = "https://www.law.cornell.edu/uscode/text/19/1508"
_CFR = "https://www.ecfr.gov/current/title-19/chapter-I/part-190/section-190."
CFR_190_10, CFR_190_15, CFR_190_35 = _CFR + "10", _CFR + "15", _CFR + "35"
CFR_190_51, CFR_190_72, CFR_190_82 = _CFR + "51", _CFR + "72", _CFR + "82"
CFR_190_7, CFR_190_8 = _CFR + "7", _CFR + "8"
CBP_ACE = "https://www.cbp.gov/trade/automated/news/drawback"
FR_TFTEA = "https://www.govinfo.gov/content/pkg/FR-2018-12-18/html/2018-26793.htm"

IMPORT_ENTRY = "import_entry"
FIVE_YEARS = 60

WINDOW = ClaimWindow(
    anchor=DeadlineAnchor.IMPORT_DATE,
    months=FIVE_YEARS,
    basis="5 years after the designated merchandise was imported (19 USC 1313(r)(1); "
    "19 CFR 190.51(e)(1)); claims not completed by then are abandoned",
    sources=(USC_1313, CFR_190_51),
    lapses=True,
)

_RULING = (
    "Manufacturing ruling number: a general ruling (19 CFR 190.7) or a specific ruling (190.8)"
)
_MANUFACTURING_RECORDS = (_RULING, "Manufacturing records tracing the imported merchandise")

CLAIM_TYPES = (
    ClaimType(
        "MANUFACTURING_DIRECT",
        "Manufacturing, direct identification",
        "19 USC 1313(a); 19 CFR 190.21",
        records=_MANUFACTURING_RECORDS,
    ),
    ClaimType(
        "MANUFACTURING_SUBSTITUTION",
        "Manufacturing, substitution",
        "19 USC 1313(b); 19 CFR 190.22",
        records=_MANUFACTURING_RECORDS,
    ),
    ClaimType(
        "REJECTED",
        "Rejected merchandise",
        "19 USC 1313(c); 19 CFR 190.41",
        records=("Evidence the goods didn't conform to sample or specifications",),
        notes=("Export within 5 years of importation.",),
    ),
    ClaimType(
        "UNUSED_DIRECT",
        "Unused merchandise, direct identification",
        "19 USC 1313(j)(1); 19 CFR 190.31",
        records=("CBP Form 7553 notice of intent to export, unless prior notice is waived",),
        notes=(
            "Export within 5 years of importation and before the claim is filed.",
            "File CBP Form 7553 at least 5 working days before export (19 CFR 190.35(a)).",
        ),
    ),
    ClaimType(
        "UNUSED_SUBSTITUTION",
        "Unused merchandise, substitution",
        "19 USC 1313(j)(2); 19 CFR 190.32",
    ),
    ClaimType(
        "PETROLEUM",
        "Finished petroleum derivatives, substitution",
        "19 USC 1313(p)",
    ),
)

RULES = (
    declaration_required("proof of export (EEI or export record)"),
    fact_required(
        IMPORT_ENTRY,
        "import_entry_missing",
        "Add the import entry number and line item of the merchandise you draw back on.",
    ),
    date_fact_required(
        "import_date",
        "import_date_missing",
        "Add the date the designated merchandise was imported; the 5-year window counts from it.",
    ),
    exported_within(
        months=FIVE_YEARS,
        from_key="import_date",
        code="exported_after_window",
        message="This export is more than 5 years after the import; unused and rejected "
        "merchandise must be exported within 5 years to qualify (19 USC 1313(c), (j)(1)).",
        claim_types=frozenset({"UNUSED_DIRECT", "REJECTED"}),
    ),
)

DRAWBACK = IncentiveProgram(
    "DRAWBACK",
    "Duty drawback (19 USC 1313)",
    rules=RULES,
    declaration_fields=(IMPORT_ENTRY, "import_date"),
    kind=ProgrammeKind.DRAWBACK,
    sources=(USC_1313, CFR_190_51, CBP_ACE, FR_TFTEA, USC_1504, USC_1508, CFR_190_15),
    windows=(WINDOW,),
    claim_types=CLAIM_TYPES,
    steps=(
        ClaimStep(
            "Designate the import", "you", "The import entry and line the export draws back on."
        ),
        ClaimStep(
            "Notice of intent to export",
            "your customs broker",
            "CBP Form 7553, at least 5 working days before export, for unused merchandise "
            "unless prior notice is waived (19 CFR 190.35(a)).",
        ),
        ClaimStep(
            "Export and keep the proof",
            "you",
            "Date, exporter, description, quantity, Schedule B or HTSUS number and destination "
            "(19 CFR 190.72).",
        ),
        ClaimStep(
            "File the claim in ACE",
            "your customs broker",
            "Within 5 years of the import; only electronic claims since 24 Feb 2019.",
        ),
        ClaimStep(
            "Liquidation",
            "CBP",
            "A claim not liquidated within 1 year is deemed liquidated as claimed "
            "(19 USC 1504(a)(2)).",
        ),
        ClaimStep("Refund received", "CBP", "Generally 99% of the duties, taxes and fees paid."),
    ),
    records=(
        "Import entry number and line item of the designated merchandise, with its ITIN "
        "(19 CFR 190.51(a)(2)(viii))",
        "Proof of export (19 CFR 190.72)",
        "Transfer records when the claimant isn't the importer (19 CFR 190.10)",
        "The exporter's waiver or assignment of the right to claim (19 CFR 190.82)",
        "Keep every record until 3 years after the claim liquidates (19 USC 1508(c)(2); "
        "19 CFR 190.15)",
    ),
    notes=(
        "Your customs broker files the claim in ACE; EximFlow tracks it and never files.",
        "CBP Form 7551 and the certificate of delivery (Form 7552) are no longer used.",
    ),
)

PARAMETERS = (
    PackParameter(
        key="drawback_refund_share",
        label="Drawback refunded, as a share of the duties, taxes and fees paid",
        value="99",
        unit="%",
        sources=(USC_1313, CFR_190_51),
        applies_to="drawback claims (19 USC 1313(l)(2))",
    ),
    PackParameter(
        key="drawback_deemed_liquidation",
        label="A drawback claim not liquidated in this time is deemed liquidated as claimed",
        value="1",
        unit="years",
        sources=(USC_1504,),
        applies_to="drawback claims (19 USC 1504(a)(2)(A))",
    ),
    PackParameter(
        key="drawback_record_retention",
        label="Drawback records kept after the claim liquidates",
        value="3",
        unit="years",
        sources=(USC_1508, CFR_190_15),
        applies_to="drawback claims (19 USC 1508(c)(2))",
    ),
)
