# 0126 · The refund and incentive tracker beyond India

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0012 (pack framework), 0045 (incentives via packs), 0084 (pack tariff data),
  0105 (effective-dated parameters, close guard); hard rules 9 and 11

## Context

The tracker (ADR 0045) was built around India: programmes were a code, a name and blocker rules;
the claim deadline was whatever a person typed; "received" needed a credited amount. Exporters
elsewhere claim different things on different clocks: US drawback runs five years from the
*import*, China's export VAT rebate is declared by 30 April of the year after export, and EU
inward processing or Mexico's IMMEX aren't refunds at all but reliefs discharged by exporting.
The core must handle all of them without knowing any of them (hard rule 9), and every fact must
come from a primary source or say that it doesn't (hard rule 11).

## Decision

### Pack data (`app/packs/base.py`)

1. **`ProgrammeKind`** on every programme (required keyword, so no pack can forget it):
   `incentive` (a credit or grant: RoDTEP, EEG), `refund` (taxes paid come back: export VAT
   rebate, IGST refund), `drawback` (import duty comes back when goods leave), `relief` (duty
   suspended up front, discharged by exporting: inward processing, IMMEX, Advance Authorisation,
   FTZs, bonded warehouses).
2. A programme is **effective-dated with sources**: `effective_from/to` (the declarations it
   covers), `sources` (https, primary where possible), `steps` (`ClaimStep`: name, who, detail),
   `records` (what to keep), `notes`, and `verified` + `verify` (what still needs a primary
   source). A documented programme (windows, claim types or steps) must cite sources.
3. **`ClaimWindow`**: a period (`months`, `days`) or "by month/day of the next year"
   (`next_year_by`), counted from an anchor — `export_date` (the declaration date),
   `exit_date` (departure; falls back to clearance, then declaration date) or `import_date` (the
   claim fact `import_date`; for an import-side relief, its own declaration date). Windows are
   effective-dated by the anchor date, never overlap, cite sources, and an unverified window says
   what to verify. The fallbacks only ever move the anchor earlier, so a computed deadline is
   never later than the legal one (as ADR 0105 does for realisation). A window that `lapses`
   (US drawback: claims not completed in 5 years are abandoned) blocks an unfiled claim once its
   verified deadline has passed (`claim_window_closed`); windows that allow late claims (China,
   up to 36 months with proceeds) don't lapse.
4. **`ClaimType`**: kinds of claim under one programme (code, name, legal basis, extra records,
   their own windows, notes). US drawback has six (19 USC 1313(a), (b), (c), (j)(1), (j)(2),
   (p)); China has exempt-credit-refund and exempt-refund; IMMEX has inputs (18 months),
   containers (2 years) and machinery (the programme's validity).
5. **`ReliefTerms`** (reliefs only): what the authorisation is called and which claim fact
   holds its number, what debits and discharges the relief, the closing return with its
   deadline, sources. This is the pack half of the **P1 ledger hook** (item 9).
6. Built-in blockers in `IncentiveProgram.blockers`: `claim_type_missing` when a programme has
   types and the claim names none; `programme_not_in_force` when a **verified** programme doesn't
   cover the declaration date. Reusable rules gain `fact_required`, `date_fact_required` and
   `exported_within` (`app/packs/incentives.py`).
7. **Rates** stay tariff data (ADR 0084). `TariffData.costing_rates` returns verified rates only;
   automatic costing (P1 "refund rates as dated pack data in costing") must use it, and product
   classification reads show `used_in_costing`. China's export VAT rebate rates are registered
   for the codes the 2024 No. 15 and 2026 No. 2 announcements changed, from their annexes; other
   codes have no row rather than a guessed rate.

### What was checked (2026-12-02)

| Pack | Programme | Facts, primary source | Not verified |
|---|---|---|---|
| US | Duty drawback (drawback) | Claim types, 5-year window from import (19 USC 1313(r)(1)), 99 % (1313(l)(2)), ACE-only since 24 Feb 2019, Form 7553 5 working days, deemed liquidation 1 year (1504(a)(2)), records 3 years after liquidation (1508(c)(2), 19 CFR 190.15) | — |
| CN | Export VAT rebate (refund) | 2026 VAT Law rules (MOF/SAT 2026 No. 11, SAT 2026 No. 5): 30 April of the next year, 36-month late claim, methods, 备案单证 kept 10 years; 21 dated rate rows from the MOF annexes | Deadline for exports up to 2025 (repealed 2012 No. 24) |
| EU | Inward processing (relief) | UCC arts. 211, 214, 256, 257; DA 2015/2446 art. 175 (bill of discharge 30 days); Regulation 2026/2108 from 21 Sep 2027 | — |
| MX | IMMEX (relief) | Decreto IMMEX arts. 1-2, 25; Ley Aduanera arts. 59(I), 108 (2026 reform); LIVA 28-A | Live re-check of archived texts; 12-month Annex II/III goods; RGCE 4.3.1 text |
| IN | RoDTEP (incentive) | Scheme to 31 Dec 2026 (DGFT 41/2026-27); e-scrip within 1 year of scroll, valid 2 years | — |
| IN | IGST refund (refund) | 2 years from departure (CGST s.54(1)); shipping bill is the application (r.96(1)) | — |
| IN | Advance Authorisation (relief) | EO 18 months (HBP 4.40(a)); EODC within 6 months (HBP 4.43(b)) | — |
| IN | RoSCTL, drawback | Read on secondary sites only | Both (`verified=False`) |

### Core (generic)

8. **Claims** (`incentive_claims`, migration 0064): `claim_type` (checked against the
   programme, 422 `claim_type_unknown`) and `deadline_source` (`pack` / `person`, set together
   with `claim_deadline`; existing deadlines backfilled `person`). On every write a deadline
   nobody entered is recomputed from the claim's window and dates (a linked customs declaration
   supplies clearance and exit dates); a person's date stays until they send `null`. Reads add
   `programme_kind`, `claim_type_name`, `deadline_basis` and `deadline_verified`.
   `GET /incentives?due_before=` lists claims due by a date (index on tenant + deadline).
   Statuses stay generic and manual (`expired` is a person's call: some schemes allow late claims).
9. **Reliefs are discharged, not credited**: moving a relief claim to `received` needs no
   amount (ADR 0105's `credit_amount_required` applies to money kinds only), and its statuses
   read "Open", "Discharge filed", "Discharge accepted", "Discharged". Each relief claim is a
   ledger entry; `IncentiveService` calls `ReliefLedger.entry_changed(ReliefEntry)`
   (`app/services/relief_ledger.py`) in the same transaction whenever one is recorded or changes,
   with the authorisation number from the pack's `authorisation_fact`. `NoReliefLedger` takes the
   calls until P1 ("incentives-ext": AA/EPCG, IMMEX, inward processing ledgers) implements it.
10. `GET /country-packs/{code}` shows each programme's kind, direction, dates, `in_force`,
    windows (with `current`), claim types, steps, records, relief terms, notes, sources and
    `verified`/`verify`.

## Consequences

- A new country's refund is pack data plus tests; the core doesn't change.
- Deadlines are shown for US drawback, China's VAT rebate, IMMEX, India's IGST refund and any
  pack that adds a window; reliefs without a fixed period (inward processing: set per
  authorisation) take the person's date.
- Unverified facts are visible on the pack screen and listed in `docs/reference/VERIFY.md`
  (ADR 0127); they never block a claim or reach automatic costing.
- `IncentiveProgram(...)` needs `kind=`; packs written before this ADR were updated.
