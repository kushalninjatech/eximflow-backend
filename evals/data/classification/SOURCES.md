# HS classification golden set: sources (#696)

`hs_golden.jsonl` holds 500 products, each with the HS-6 code an official binding tariff
classification ruling gave it. It is data for the `classification` eval suite
(`evals/suites/classification`, gate `hs_suggestions` in `evals/gates.yaml`). Nothing in it comes
from our seed descriptions or from a model.

## Source

| Source | Publisher | What was used | Accessed |
|---|---|---|---|
| CROSS, Customs Rulings Online Search System, <https://rulings.cbp.gov/> | U.S. Customs and Border Protection | New York (`N…`) ruling letters, category "Classification" | 2026-12-11 |

Each item cites its ruling (`ruling_ref`), its public page (`url`,
`https://rulings.cbp.gov/ruling/<ref>`) and the access date (`accessed`, UTC). CBP ruling letters
are public U.S. government records.

EU EBTI (the European Commission's EBTI database,
<https://ec.europa.eu/taxation_customs/dds2/ebti/ebti_consultation.jsp>) was reachable but not used
in this version: its decisions are searched through a form, most goods descriptions are in the
issuing member state's language, and CROSS alone gave enough usable rulings over 74 chapters. The
item format keeps `source: "eu_ebti"` for a later addition (country `EU`, CN 8 digits).

## How the set was built (2026-12-11)

1. **Query.** Every ruling number `N340000` to `N351999` (12,000 numbers; rulings dated
   2024-05 to 2026-06) was read from the CROSS public ruling endpoint
   (`https://rulings.cbp.gov/api/ruling/<ref>`), eight requests at a time. 3,340 numbers exist;
   the others answer 404 (numbers are not issued densely).
2. **Filter.** Kept a ruling only when:
   - its header says `CATEGORY: Classification`;
   - it is not revoked, modified or operationally revoked (`revokedBy`, `modifiedBy`,
     `operationallyRevoked` empty);
   - its `TARIFF NO.` lists exactly one HS-6 root once chapter 98/99 codes (Section 301,
     IEEPA and other U.S. trade-remedy lines) are set aside: a ruling covering several goods with
     different codes is dropped;
   - a product name can be taken from its subject line ("The tariff classification of X from Y").
3. **Product text** (at most 600 characters): the product name from the subject, then the
   sentences that describe the goods, read from after the "you requested a tariff classification
   ruling" sentence up to the first sentence about the classification (the first naming a
   heading, subheading, HTSUS, the GRIs, the Explanatory Notes, "classif…", or "In your letter").
   Removed: every sentence with a 4+ digit number or a dotted code, the words heading,
   subheading, classified/classification, HTSUS, tariff or chapter; sentences about the request
   itself (letter, samples, photos, submitted information, laboratory, duty, origin, marking,
   importation, "we"/"our"), the signature block; sentences naming a company (Inc., LLC, Ltd,
   Co., GmbH, …) or the requester's client. Texts under 80 characters, and a text identical to an
   earlier ruling's, were dropped. This left 1,710 candidates over 74 chapters.
4. **Balance.** 500 items picked round-robin over chapters (in chapter order), and within a
   chapter round-robin over its HS-6 codes in ruling-number order, at most 30 per chapter (6 %).
   Result: 74 chapters, at most 11 items per chapter, 374 distinct HS-6 codes; rulings dated
   2024-05-17 to 2026-06-02. Ids `HS-0001` to
   `HS-0500` follow that pick order, so any prefix is spread over chapters.
5. **Check.** `tests/evals/test_classification_suite.py::test_ac1_golden_set_shape` checks the
   count, ids, URLs, dates, 6-digit codes, chapter spread, and that no product text holds a 4+
   digit code or the words heading/subheading/classified; every expected heading is in our
   nomenclature (`app/seed/reference/hs_headings.csv`).

## Grading notes

- Accuracy is graded at HS-6. The rulings give 10-digit HTSUS (import) codes; the eval asks for
  the US tariff (`US` pack, Schedule B, 10 digits for export, as #97 does), and national digits
  beyond HS-6 are not graded.
- Rulings reflect the nomenclature in force when issued (HS 2022 for this date range).
- A ruling binds only the goods it describes; the product text is that description, shortened.
  Where shortening lost a detail the ruling relied on, a correct model may still miss: that is
  measured, not hidden (no item was edited by hand).

## Refreshing

Re-run the same steps with a later ruling-number range and a new access date, keep the rules
above, and re-run the hermetic test. Then re-record live answers
(`uv run python -m evals.suites.classification.record --live`, see `evals/suites/classification/record.py`).
