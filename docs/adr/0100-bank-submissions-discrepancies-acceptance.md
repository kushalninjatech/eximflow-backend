# 0100 · Bank submissions: routes, statuses, discrepancies, acceptance and maturity

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0099 (drawings under an LC), ADR 0022 (timers), ADR 0075 (record subjects)
- Screens: BNK-01…04, LC-03f (API_PLAN §9)

## Decision

1. **One record per bill** (`bank_submissions`, number from the `bank_submission` series,
   `BS/{fy}/{seq:4}`): route `lc` (needs the LC), `dp`, `da` or `direct`; the bank the documents go
   to (a party with the `bank` role), optionally the company account to credit, the
   collecting/issuing bank as text, the drawee (a party), currency and amount (exact), tenor (days,
   0 = sight, and its wording), shipments (`bank_submission_shipments`, at least one) and documents
   (`bank_submission_documents`, originals and copies). A record subject (`bank_submission`: read
   `trade:read`, write `trade:write`); the endpoints accept `trade:write` or `finance:write`
   (documentation teams lodge bills, finance follows them up).
2. **Status machine** (`app/services/bank_submission_states.py`, pure):
   `draft → submitted → forwarded → accepted → settled`; `submitted|forwarded → settled` for sight
   bills; `submitted|forwarded|accepted → refused` (reason); `draft|submitted → cancelled`
   (reason). `submitted` records the date and the bank's reference (in India the FBN/FBC number);
   `settled` the date and optionally the amount. `PATCH` edits the terms while the bill is a draft
   and only the references, notes and documents afterwards (409 `submission_locked`). Everything
   takes `If-Match`.
3. **Under an LC** the bill must be in the LC's currency (422), the LC open (409 `lc_closed`) and
   the amount within the balance (409 `lc_amount_exceeded` with the available amount); checked at
   create, at edit and again when submitting. Reads add warnings that never block: presented after
   expiry (UCP 600 art. 6(e)) and later than the presentation period after the first sailing of its
   shipments (art. 14(c)).
4. **Discrepancies** (`bank_discrepancies`, BNK-03): `POST …/discrepancies {raised_on,
   description, document_type_code, fee}`, `PATCH …/discrepancies/{id}` (`If-Match`) to move
   `open → waiver_sought → corrected | waived | refused` with a note and the date resolved. While
   one is open (open or waiver sought), the bill can't be accepted or settled (409
   `open_discrepancies`).
5. **Acceptance** (`POST …/acceptance {date, maturity, ref}`, BNK-04): only for usance bills
   (route `da`, or tenor > 0) that are submitted or forwarded (409
   `acceptance_not_applicable`); maturity on or after the acceptance date. It schedules a
   `bank_submission.maturity` timer at 09:00 in the workspace's time zone on the maturity date
   (dedupe key per bill and date): if the bill isn't settled by then, the handler adds a task on
   the bill and appends `bank_submission.matured` (idempotent; a settled or moved bill makes it a
   no-op). Reads show `overdue` once the maturity date has passed unsettled; the register filters
   on it.
6. **Money stays with receipts.** Acceptance and settlement don't move the money track (ADR 0071:
   it follows invoices and allocated receipts, ADR 0043); `bank_submission.accepted` and
   `.settled` events carry the shipments, amount and maturity for the money module. Lodging the
   documents is a documents-track fact (ADR 0101).
