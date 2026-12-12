# Proof-of-export evidence per pack (#69)

Code reading only, 2026-12-05. Repo: `eximflow-wt/dev-contract` at 75050be9 (origin/dev). No law was researched for this file.

**Method.**
- Every `TaxTreatment` was dumped from `app.packs.registry.PACKS` with the repo's venv. This covers all 31 packs, including EU member-state rows built in `app/packs/eu/einvoice.py`.
- Each row was cross-checked against `docs/reference/verify_register.yaml` anchors of the form `pack:XX:tax_treatment:CODE[:evidence]`.
- `TaxTreatment` and `EvidenceRule` are defined in `app/packs/facts.py:212-260`. A `Deadline` has a `start: StartEvent`, `days` or `months`, a `day_count` and `end_of_month`.

**Document-type registry.**
- The registry is the `document_types` table, seeded by Alembic migrations: `alembic/versions/0013_documents.py` (`DOCUMENT_TYPES`), plus 0024, 0051, 0054, 0065, 0071 and others.
- The unit-test mirror is `KNOWN_DOCUMENT_TYPES` in `tests/packs/pack_contents.py:40`. `problems()` flags any evidence document code outside it, and the integration test `test_pack_document_types_exist` checks the database.

## Table: export, zero-rated and exempt treatments

"Status" is the treatment's provenance; the evidence rule has its own status. Packs are in registry order.

| Pack | Treatment (effect) | Treatment status | Evidence documents | Deadline (amount, unit, start) | Consequence | Evidence status | Register id |
|---|---|---|---|---|---|---|---|
| IN | EXPORT_LUT (zero_rated; abroad, SEZ) | verified | CUSTOMS_DEC | 3 months, calendar, from `invoice_date` ("leave India within three months of the invoice date") | **none** | to_verify (source "CGST Rules r.96A(1)(a)" with no URL; "confirm the period, what it is counted from and the evidence document") | IN-LUT-EXPORT-WINDOW (evidence) |
| IN | EXPORT_IGST_PAID (taxed, refunded) | verified | **no evidence rule** | – | – | – | – |
| AE | EXPORT_ZERO_RATED (zero_rated) | to_verify | CUSTOMS_DEC, BL, SWB, AWB, CMR | 90 days, calendar, from `time_of_supply` (FTA may extend, art. 30(7)) | "Standard rate (5%) applies … (art. 30(9))" | to_verify | AE-EXPORT-ZERO-RATE (treatment), AE-EXPORT-EVIDENCE (evidence) |
| EU (union) | EXPORT_EXEMPT (zero_rated, art. 146) | to_verify | CUSTOMS_DEC | **none** | **none** | to_verify ("AES exit message … national rule, to confirm per member state") | EU-EXPORT-EXEMPTION, EU-EXPORT-EVIDENCE |
| EU (union) | INTRA_EU_SUPPLY (zero_rated, art. 138, `union`) | verified | **no evidence rule** | – | – | – | – |
| EU (union) | REVERSE_CHARGE (`union`) | verified | no evidence rule (not an export) | – | – | – | – |
| EU · PL | EXPORT_EXEMPT (copy of the union row + KSeF link) | to_verify | CUSTOMS_DEC (copied from the union row) | **none** | **none** | to_verify | EU-PL-KSEF (treatment), EU-PL-EXPORT-EVIDENCE (evidence) |
| EU · PL | INTRA_EU_SUPPLY (KSeF link) | to_verify | **no evidence rule** | – | – | – | EU-PL-KSEF |
| EU · IT | INTRA_EU_SUPPLY (SdI link) | to_verify | **no evidence rule** | – | – | – | EU-IT-SDI |
| EU · other 25 states | no member-state rows; they inherit the union rows | – | as union | as union | as union | as union | – |
| US | DESTINATION_CONTROL_STATEMENT (export_control legend, no tax effect) | verified | none (not a tax treatment; the US has no federal VAT, register US-NO-FEDERAL-VAT) | – | – | – | – |
| CA | EXPORT_ZERO_RATED (zero_rated, ETA Sch. VI Pt V s.12) | verified | **no evidence rule** (a note mentions "evidence of the exportation satisfactory to the Minister" for the s.1 variant) | – | – | – | – |
| MX | EXPORT_ZERO_RATE (zero_rated, LIVA art. 29 fr. I) | to_verify | CUSTOMS_DEC (A1 pedimento with the CFDI folio fiscal) | **none** ("whether any deadline applies" is to verify) | **none** | to_verify | MX-EXPORT-ZERO-RATE (treatment and evidence) |
| CN | EXPORT_ZERO_RATED (VAT Law 2026 art. 10) | verified | **no evidence rule** | – | – | – | – |
| VN | EXPORT_ZERO_RATED (Law 48/2024 art. 9, from 2025-07-01) | verified | CI, PAYMENT_ADVICE, CUSTOMS_DEC | **none** | **none** | verified (luat48.pdf) | none |
| TH | EXPORT_ZERO_RATED | verified | **no evidence rule** | – | – | – | – |
| BD | EXPORT_ZERO_RATED (VAT & SD Act 2012 s.21, s.23) | verified | **no evidence rule** | – | – | – | – |
| KR | EXPORT_ZERO_RATED (VAT Act art. 21(1)) | verified | **no evidence rule** | – | – | – | – |
| KR | LOCAL_LC_SUPPLY (zero_rated, domestic, local L/C or purchase confirmation) | verified | **no evidence rule** | – | – | – | – |
| JP | EXPORT_EXEMPT (CTA art. 7) | verified | CUSTOMS_DEC | **none** (retention only: JP-EXPORT-EVIDENCE-RETENTION) | **none** | verified (NTA 6551) | none for the evidence rule |
| ZA | EXPORT_ZERO_RATED (VAT Act s.11(1)(a); IN 30/31) | verified | CUSTOMS_DEC, CI, PO, BL, SWB, AWB, CMR, PAYMENT_ADVICE | 90 days, calendar, from `earlier_of_invoice_or_payment` | "output tax is accounted for; can be reclaimed within 5 years once the proof is obtained" | verified (SARS IN 30, IN 31) | none (retention: ZA-EXPORT-PROOF-RETENTION) |
| EG | EXPORT_ZERO_RATED (VAT Law 67/2016 art. 3) | verified | **no evidence rule** | – | – | – | – |

**Packs with no `TaxTreatment` at all:**
- **GB, SG, SA, HK**;
- also `_global`, AU, BR, CH, ID, KE, LK, MA, MY, NG, PH, TR, TW.

SA's `pack.py` docstring says tax treatments "follow"; GB has VAT invoice facts but no zero-rating row. For these packs #69 has nothing to create a task from.

## Findings

1. **Unknown document codes: none.** Every evidence code (CUSTOMS_DEC, CI, PO, BL, SWB, AWB, CMR, PAYMENT_ADVICE) is seeded in 0013 and listed in `KNOWN_DOCUMENT_TYPES`.

   There is a granularity gap, though. The proof each regime actually names collapses into the generic `CUSTOMS_DEC`:
   - AE: customs exit certificate (register AE-EXIT-CERTIFICATE);
   - EU / PL: AES exit confirmation;
   - IN: shipping bill;
   - MX: A1 pedimento.

   A "Collect proof of export" task can't tell an export declaration from an exit confirmation. Any new code needs a migration plus a `KNOWN_DOCUMENT_TYPES` entry.
2. **Treatments with an evidence rule: 8 rows across 7 packs** (IN, AE, EU union, EU·PL, MX, VN, JP, ZA). **Only 3 have a deadline:** IN (3 months from invoice date), AE (90 days from time of supply) and ZA (90 days from the earlier of invoice or payment). **Only AE and ZA state a consequence.**
3. **Evidence with no deadline:** EU union and PL, MX, VN, JP. The #69 task would have no due date. The PL register entry EU-PL-EXPORT-EVIDENCE describes a deadline and consequence (art. 41 ust. 6–9: evidence before the return deadline, else the next period, then the domestic rate). They are **not encoded**: the PL row is a plain copy of the union rule (`einvoice.py:386`).
4. **Zero-rated treatments with no evidence rule** (to_verify gaps, not guesses):
   - IN EXPORT_IGST_PAID, EU INTRA_EU_SUPPLY (union, IT, PL), CA, CN, TH, BD, KR (×2) and EG;
   - plus GB, SG, SA and HK, which have no treatments at all.
5. **IN EXPORT_LUT evidence:** no consequence, and its only source is a bare citation (no URL), while the treatment itself is verified.
6. **Register coverage:** rows with no register id: VN, JP and ZA evidence (verified, so none is needed), and the CA, CN, TH, BD, KR and EG treatments (verified). Every to_verify evidence rule has a register id.
7. **Start events in use:** `invoice_date`, `time_of_supply`, `earlier_of_invoice_or_payment`. The #69 task needs those three dates (time of supply and payment date) available on the invoice.

## Comment for #69

> Pack audit (code only, dev 75050be9):
>
> - **Evidence rules exist on 8 export rows:** IN EXPORT_LUT, AE, EU EXPORT_EXEMPT (and PL's copy), MX, VN, JP, ZA.
> - **Only 3 have a deadline:** IN (3 months from invoice date), AE (90 days from time of supply), ZA (90 days from the earlier of invoice or payment).
> - **Only AE and ZA state a consequence.** EU/PL, MX, VN and JP tasks would have no due date.
> - **PL's deadline isn't encoded.** Register EU-PL-EXPORT-EVIDENCE describes one (before the return deadline), but the pack only copies the union rule.
> - **No evidence rule** on IN EXPORT_IGST_PAID, EU INTRA_EU_SUPPLY (union, IT, PL), CA, CN, TH, BD, KR ×2 and EG. GB, SG, SA and HK have no tax treatments at all.
> - **All evidence document codes exist** in the registry (0013 seed, `KNOWN_DOCUMENT_TYPES`). The exit proofs (AE exit certificate, AES exit message, shipping bill, pedimento) all collapse into `CUSTOMS_DEC`.
>
> Suggest: when a treatment has an evidence rule without a deadline, create the task without a due date. When there is no rule, create no task. List the gaps above as to_verify register items rather than guessing.
