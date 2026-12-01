# C5–C6 · Money and India post-shipment

Branch `feat/money-india` (Build 2). Migration `0055` (down `0040`). ADRs 0102–0105.
Scope: API_PLAN §11 C5 rows, §12 C6 rows, §2 `/country-packs` rows; checklist §4.10–§4.12;
SCOPE_OF_WORK §8 C5 and C6 exit checks. Builds on ADRs 0043–0045 (payments), 0071–0073 (tracks),
0074–0075 (archive, record framework), 0081 (paths, x-screens).

## What exists (M10, Build 1)

Invoices (issued straight away, numbered), payments received, allocations, matching, FX rates
(upsert), payment settings, reminders through Approvals, realisation records through the pack's
stages, incentive claims with blockers. Ageing exists as a pure engine and on the summary, with no
route. The shipment closes only when all four tracks are complete; money `realised` needs every
realisation record complete, regulatory `complete` needs no open incentive claim.

## What this branch adds

| # | Item | Where |
|---|---|---|
| 1 | Invoice drafts (`draft: true` on create, no number), `PATCH /invoices/{id}` (draft only, If-Match), `POST …/finalize` (numbers, locks, starts collections), `POST …/transitions {to: cancelled, reason}` (refused while money is matched or notes are live) | `invoice_lifecycle_service.py`, ADR 0102 |
| 2 | Credit and debit notes `GET/POST /invoices/{id}/notes`, `PATCH …/{note_id}` (amount, reason, date, cancel): exact effect on the invoice through `credited_amount`/`debited_amount`; a fully credited invoice is `credited` | same, `payments/balance.py` (pure) |
| 3 | `DELETE /payments/{id}/allocations/{allocation_id}`: the allocation is kept as reversed (who, when, why), invoice and payment balances restored exactly, the auto-created realisation record is cancelled (refused once a later realisation step or a certificate is recorded), collections re-armed | `payment_service.py` |
| 4 | `GET /payments/ageing?group_by=buyer&currency=`: buckets per currency and in the base currency at explicit rates (rate, date, source returned; missing rates listed), LC-secured share, tenant-local today, buyers paged | `ageing_report_service.py`, ADR 0103 |
| 5 | `GET /reminders`: due-soon and overdue invoices with the last reminder, the next tone and whether one can be drafted now | `collections_service.py` |
| 6 | `PATCH/DELETE /fx-rates/{id}` (version + archive); a rate used by a live allocation can't be changed or archived (409); the POST upsert no longer silently rewrites a used rate | `payment_service.py` |
| 7 | IRMs (`inward_remittances` + allocations): `GET/POST /irms`, `GET /irms/{id}`, `POST /irms/{id}/allocations` (to invoices and shipping bills), `DELETE …/allocations/{id}`; pack-defined (IN: IRM, IFSC, AD code, purpose codes) | `remittance_service.py`, ADR 0104 |
| 8 | `POST /ebrcs/import` (DGFT e-BRC data: the documented `fetchEBRCDetails` JSON, or CSV/XLSX with those columns or the printed e-BRC labels), stored as `realisation_certificates`, matched to realisation records (reference + currency + exact amount, subsets, ambiguity refused), completing their stages; `GET /ebrcs` | `certificate_service.py`, `packs/in_/ebrc.py` (test-first), ADR 0104 |
| 9 | Country packs: `GET /country-packs`, `GET /country-packs/{code}` (effective-dated parameters, realisation periods, schemes), `PUT /workspace/country-packs` (destination packs) | `country_pack_service.py`, ADR 0105 |
| 10 | Close guard: the refusal names the post-shipment obligations (`invoices_paid`, `realisation`, `realisation_certificate`, `incentive_claims`); facts ignore drafts and cancelled realisation records; a claim is `received` only with its credited amount | `tracks.py`, `shipment_tracks.py`, ADR 0105 |

Record framework (ADR 0075): new subjects `invoice_note`, `inward_remittance`,
`realisation_certificate` (finance permissions), so files, comments, tasks and history work on them.
Migration 0055 adds them to the subject CHECKs by reading the constraint first (order-independent
when the lead re-chains Build 2 migrations).

## Tables (migration 0055, forced RLS on every new table)

- new: `invoice_notes`, `inward_remittances`, `inward_remittance_allocations`,
  `realisation_certificates`, `workspace_country_packs`
- changed: `invoices` (nullable `ref` while draft, `credited_amount`, `debited_amount`,
  `finalized_at`, statuses `draft`/`credited`, balance CHECKs), `payment_allocations` (reversal
  columns), `realisation_records` (`cancelled` status, `certificate_id`), `fx_rates` (`version`,
  `archived_at`, live-only unique index)

## Seams for other Build 2 work

- `ShippingBillDirectory` (`app/services/payments/shipping_bills.py`): IRM allocations accept a
  `customs_declaration_id` resolved through it. Main has no customs declarations yet, so the wired
  implementation finds none (422 `declaration_not_found`) and allocations carry the shipping bill
  number, date and port as text. customs-lc-bank wires a reader over `customs_declarations`.

## Regulatory facts (verified 2026-12-01, primary sources in ADR 0104/0105)

- Realisation period (RBI, FEMA): 9 months to 13-11-2025; 15 months 14-11-2025 → 04-06-2026;
  9 months 05-06-2026 → 30-09-2026; from 01-10-2026 (FEMA 23(R)/2026-RB as amended by
  FEMA 23(R)/(1)/2026-RB) 9 months from the date of shipment, 12 months when invoiced in INR.
- e-BRCs are self-certified by exporters from bank IRMs (DGFT TN 33/2023-24); API fields from the
  DGFT eBRC technical specification v1.3. The bulk-download file's columns are not published:
  the CSV/XLSX header aliases are `TODO(verify)`.

## Acceptance (C5 + C6 exits, AI off, over HTTP)

`tests/integration/e2e/test_money_india.py`: invoice (draft) → finalize → part receipt with bank
charges → allocate → ageing correct in USD and INR → credit note → undo and redo an allocation →
IRM allocated to the invoice and shipping bill → e-BRC file imported and matched → RoDTEP and IGST
refund credits recorded → shipment closes; an earlier close attempt is refused naming the
missing e-BRC and incentive credits.

## Evidence

- Acceptance: `tests/integration/e2e/test_money_india.py::test_money_and_india_post_shipment_acceptance`
  passes over HTTP with every AI feature off (`PUT /ai/features/all {enabled: false}`; no `ai_runs`
  row, no `government_filing` approval). The early close returns 409 with
  `missing = [track:money:complete, track:regulatory:complete, realisation_certificate,
  incentive_claims]`; after the e-BRC import only `[track:regulatory:complete, incentive_claims]`;
  after the RoDTEP and IGST refund credits the shipment closes.
- Ageing: USD 4,425.00 in 1-30 days = INR 371,700.00 at the listed bank rate 84.00 (2026-11-30);
  after a USD 25.00 credit note, INR 369,600.00.
- Tests added: 176 unit (pack reader and periods, balance, matching, file reading, report rates,
  close obligations, schemas, cursors), 109 integration (lifecycle, notes, undo, FX, ageing,
  reminders, IRMs, e-BRC import, country packs, RLS for the five new tables, e2e).
- Migration 0055 round-trips on an empty database and matches the models
  (`tests/integration/test_migrations.py`); `make api-coverage-check`: ok.
