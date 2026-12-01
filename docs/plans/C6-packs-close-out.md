# C6 · Packs close-out: refunds and incentives beyond India, one list of what's unverified

Branch `feat/packs-close-out` (Build 3 wave B). Migration `0064` (down `0057`). ADRs 0126–0127.
Scope: Build Map row "Refund and incentive tracker" (core v1, BUILD_PLAN B3B packs-close-out),
`docs/reference/VERIFY.md` for the owner, and pack consistency for the coverage page.

## What existed

Incentive claims per shipment and programme with pack blocker rules (ADR 0045), linked to customs
declarations (ADR 0104), a `received` status that needs the credited amount (ADR 0105), India's
programmes with rules and RoDTEP rates as dated tariff data (ADR 0084). Other packs listed
programme names only; deadlines were typed by hand; reliefs couldn't be closed without an amount.

## What this branch adds

| # | Item | Where |
|---|---|---|
| 1 | Programme kinds (incentive, refund, drawback, relief), effective dates, claim windows, claim types, steps, records, relief terms, sources, `verified`/`verify` on every programme | `app/packs/base.py`, ADR 0126 |
| 2 | US duty drawback: six claim types, 5-year window from import, rules (import entry and date, 5-year export limit for unused and rejected goods), parameters (99 %, deemed liquidation, records) | `app/packs/us/drawback.py` |
| 3 | China export VAT rebate: 2026 rules, two methods, 30 April deadline, 21 dated rates from the 2024 No. 15 and 2026 No. 2 annexes | `app/packs/cn/rebate.py`, `cn/tariff.py` |
| 4 | EU inward processing and Mexico IMMEX as reliefs with ledger terms | `eu/relief.py`, `mx/immex.py` |
| 5 | India: kinds, RoDTEP/RoSCTL end dates, IGST refund window, Advance Authorisation relief terms; drawback and RoSCTL marked unverified | `in_/programmes.py` |
| 6 | Claim types and pack-computed deadlines on claims (`claim_type`, `deadline_source`), `due_before` filter, built-in blockers, reliefs discharged without an amount, `ReliefLedger` hook for P1 | migration 0064, `incentive_service.py`, `relief_ledger.py` |
| 7 | Unverified rates never reach automatic costing (`TariffData.costing_rates`, `used_in_costing`) | `app/packs/tariff.py` |
| 8 | Pack depth per capability on `GET /country-packs(/{code})`; programme detail | `app/packs/coverage.py`, `country_pack_service.py`, ADR 0127 |
| 9 | `docs/reference/VERIFY.md` from `verify_register.yaml`, `make verify-report`, a test that fails on any unregistered note or datum | `scripts/verify_report.py`, ADR 0127 |

## Sources

Primary sources were read for every fact marked verified (ADR 0126 lists them): law.cornell.edu
(19 USC), eCFR (19 CFR 190), CBP, govinfo (83 FR 64942); chinatax.gov.cn and szs.mof.gov.cn;
EUR-Lex (UCC, DA 2015/2446, Regulation 2026/2108); DOF, diputados.gob.mx and SAT (archived copies,
marked to re-check live); DGFT, CBIC and customs public notices. Facts read only on secondary
sites are `verified=False` and listed in VERIFY.md.

## Acceptance

- [x] Parametrised pack-data tests: every programme of every pack (kinds, codes, sources, dates,
  windows dated, sourced and non-overlapping, claim types, relief terms, clean copy); every rate
  row (dated, non-overlapping per code, sourced, valid code of a real programme); deadlines and
  blockers per documented programme (`tests/packs/test_programmes.py`, `test_rate_data.py`).
- [x] Tracker integration tests per pack (`tests/integration/payments/test_refund_tracker.py`):
  US drawback lifecycle to credited, US export after the window, CN rebate lifecycle and the
  pre-2026 window marked to verify, EU inward processing discharged without an amount, MX IMMEX
  stays by claim type, IN IGST deadline and RoDTEP scheme end, Advance Authorisation discharged,
  the relief-ledger hook, pack detail and capabilities.
- [x] Coverage table pinned (`tests/packs/test_coverage.py`); VERIFY register complete and
  `VERIFY.md` up to date (`tests/scripts/test_verify_report.py`).
- [x] Migration 0064 round trip and model/schema match (`tests/integration/test_migrations.py`).
- [x] `EXIMFLOW_REQUIRE_DOCKER=1 make check` green.

## Not in this branch

- The relief ledgers themselves (quantities in, discharged, open per authorisation; closing
  returns): P1-W2 "incentives-ext" implements `ReliefLedger`.
- Refund rates in automatic costing: P1-W1 "sell-extras" reads `TariffData.costing_rates`.
- China's full rebate-rate library and India's full RoDTEP schedule (licensing and size).
