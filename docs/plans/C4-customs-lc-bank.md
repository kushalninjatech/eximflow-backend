# C4 — Customs, letters of credit and bank (plan)

*Build 2, branch `feat/customs-lc-bank`, migration `0054` (down `0050` after the Build 2 re-chain; was `0040`), ADRs 0098–0101.*
Scope: API_PLAN §8 (customs) and §9 (letters of credit and bank, C4 rows; bank facilities are P2),
CORE_PRODUCT_CHECKLIST §4.8 and §4.9, screens CUS-01…05, LC-01…06, BNK-01…04.

## Exit check (SCOPE_OF_WORK §8, C4)

"SB and LEO recorded; an LC presentation tracked to acceptance", by hand, AI off, over HTTP:
shipment → customs job → checklist v1 returned with corrections → v2 approved → shipping bill
recorded (IN pack validation; an invalid one refused) → LEO and EGM events → regulatory track
cleared; LC created by hand → linked to the SO and the shipment → scrutiny recorded → bank
submission under the LC → discrepancy recorded → resolved → accepted with maturity → utilisation
shows the drawing and the balance. Test: `tests/integration/e2e/test_c4_customs_lc_bank.py`.

## Design in one page

| Area | Records (tables) | Rules |
|---|---|---|
| Customs job (CUS-02/03) | `customs_jobs` (one per shipment), `customs_job_charges`, `customs_checklists` | Singleton under the shipment: `GET` returns an empty job (version 0) until the first `PUT` (`If-Match: W/"0"`). The broker is a party with the `customs_broker` role. Checklist versions are documents (type `CUSTOMS_CHECKLIST`, uploaded or an existing document); only the latest pending version can be decided; a return needs corrections; a new version supersedes a pending one. History on the shipment. |
| Declarations (CUS-01/04/05) | `customs_declarations`, `customs_declaration_lines`, `customs_declaration_events` | Generic core: shipment, country, type, number/date, office, value basis, value in FC and in the customs currency, rate, lines, `data` for pack fields. The country pack declares each type's fields, line fields, number/office shapes, value tolerance and event kinds (IN: `leo`, `egm`, `ooc`, `amendment`; `_global`: `release`, `exit`, `amendment`) with a generic effect (`cleared`, `exited`, `amended`). Status: draft → filed → cleared → completed, or cancelled with a reason. Filing with a government system is never done by us: we record outcomes. |
| Regulatory track (ADR 0072 §5) | facts read by the coordinator | A filed declaration of the shipment's direction is evidence for `filed`; a `cleared` event for `cleared` (as the CUSTOMS_CLEARED / IMPORT_CLEARED milestones are). Producers send `TracksRefreshRequested`. |
| LC (LC-01…06) | `letters_of_credit` (+ `status_reason`, `status_changed_at`, `scrutiny_version`, nullable `raw_text`, status `cancelled`), `lc_links`, `lc_scrutiny_items` | Create by hand (structured MT700-shaped fields) or from MT700 text; `PATCH` with `If-Match`; transitions (review: under_review, accepted, amendment_requested; end: closed, cancelled, expired) with guards; scrutiny per clause (header tags + 46A/47A clauses; decisions ok / amend / accept_risk; stale when the clause text changed); links to sales orders and shipments (archived on unlink, 409 while a live drawing uses the shipment; the shipment's own `lc_id` is set through the coordinator); utilisation per UCP 600 art. 30 (39A tolerance, 5 % less when partial shipments are not allowed), drawings, balance, countdowns. |
| Bank submissions (BNK-01…04, LC-03f) | `bank_submissions`, `bank_submission_shipments`, `bank_submission_documents`, `bank_discrepancies` | Routes lc / dp / da / direct; status draft → submitted (bank reference, e.g. FBN) → forwarded → accepted (usance) → settled; refused / cancelled with a reason. Under an LC: same currency, LC open, amount within the balance. Discrepancies (open → waiver_sought → corrected / waived / refused) block acceptance and settlement while open. Acceptance records date, maturity and reference and schedules a maturity timer (task + event on the maturity date when not settled). Lodging documents is evidence for the documents track `released` (as DOCS_TO_BANK is). |

Every new business record registers as a subject (`customs_declaration`, `bank_submission`) so
files, comments, tasks, history, search and lookup work on them; the customs job and checklists
record their history on the shipment.

## Endpoints (ADR 0081 paths, `x-screens` per API_PLAN)

- `GET/PUT /shipments/{shipment_id}/customs-job` · `POST …/customs-job/checklists` ·
  `POST …/customs-job/checklists/{version_no}/decision`
- `GET /customs-declaration-types` · `GET/POST /customs-declarations` ·
  `GET/PATCH /customs-declarations/{customs_declaration_id}` · `POST …/events` · `POST …/transitions`
- `POST /letters-of-credit` (structured or MT700) · `PATCH /letters-of-credit/{id}` ·
  `POST …/transitions` · `GET/PUT …/scrutiny` · `POST …/links` · `DELETE …/links/{link_id}` ·
  `GET …/utilisation`
- `GET/POST /bank-submissions` · `GET/PATCH /bank-submissions/{bank_submission_id}` ·
  `POST …/transitions` · `POST …/discrepancies` · `PATCH …/discrepancies/{discrepancy_id}` ·
  `POST …/acceptance`

## Steps

1. Plan, ADRs 0098 (customs), 0099 (letters of credit), 0100 (bank submissions), 0101 (track facts
   from customs and the bank).
2. Constants, models, migration 0054 (12 tables, RLS, subject CHECKs, `CUSTOMS_CHECKLIST` type).
3. Pack declaration schema (`app/packs/customs.py`), `_global` and IN shipping bill / bill of entry.
4. Customs: repositories, schemas, services, endpoints, tests.
5. LC: structured create, edit, transitions, scrutiny, links, utilisation, tests.
6. Bank submissions, discrepancies, acceptance + maturity timer, tests.
7. Track facts (regulatory, documents) in the coordinator + tests.
8. Acceptance e2e, `make api-coverage`, gate.

## Out of scope (owners)

Covering letter generation (document engine, documents-messages), messages to the CHA or the
buyer (`POST /messages`), receipts against a settled bill (money-india), bank facilities (P2),
bill of entry details with duty breakdown (P1: the IN pack type exists, its duty fields are P1).
