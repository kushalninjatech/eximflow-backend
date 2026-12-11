# 0374 · Bank statements as records and debit matching

- Status: accepted
- Date: 2026-12-11
- Extends: ADR 0043 (payments received and statement import), 0122 (payments out), 0067 (bank
  details are encrypted), 0074 (records), 0025 (costs are hidden from some roles)
- Screens: RCP-02 · Build Map: BM-143 (feeds BM-147)

## Context

An uploaded statement turned its credits into receipts and threw the rest away: debits were only
counted, the file was not kept, and finance could not see which lines were reconciled. A
reconciliation needs the whole statement as a record, with each line matched or explained.

## Decision

1. **Every upload is kept.** `POST /payments/statements` works as before for credits and also
   stores a `bank_statements` row (ref `BST/{fy}/{seq:4}`, format, period, opening and closing
   balance when the file has them, line counts, status) and a `bank_statement_lines` row for every
   line, credits and debits. The response gains `statement_id`. The file is stored once as a
   `BANK_STATEMENT` document (`DocumentService.store_generated`, its own lineage: a statement is
   not a trade document and is not rendered).
2. **Same file, same statement.** One statement per file content (`file_sha256`) in a workspace.
   Uploading the same bytes again keeps nothing new and answers with the existing `statement_id`
   and `already_imported: true`. The answer stays `201` like every upload: the existing import
   tests pin it, and the credits' own duplicate counting is unchanged. Overlapping statements are
   allowed: a line already kept from an earlier statement (same account, direction, value date,
   amount, currency and bank reference, else counterparty and text, as credits dedupe) is not kept
   twice.
3. **Account.** The file's IBAN or account number is compared with the workspace's live company
   bank accounts (read decrypted by the ORM, never stored or logged, ADR 0067). One match gives
   `bank_account_id`; none or several leave it null and the status `unresolved_account`. The
   statement keeps only the account masked to its last four characters.
4. **Lines.** Credits are `matched` to the receipt they created (`matched_type = payment`); a
   credit's link is fixed and cannot be unmatched. Debits start `unmatched`.
5. **Debit matching** is by a person (`finance:write`), never automatic. Suggestions are recorded
   payments out dated within 5 days of the line's value date, in the line's currency or whose
   account was debited in it (ADR 0122 §1), whose amount equals the line's, or differs by no
   more than their recorded bank charges (or whose converted amount equals the line's). The score
   rises with date proximity and when the payment's bank reference appears in the line's
   references. A payment out matches at most one line (partial unique index; `409
   already_matched`); a different currency with no converted match is `422
   match_currency_mismatch`, an amount outside the charges `422 match_amount_mismatch`. Suggesting
   and matching read what we pay suppliers, so they need payables visibility (`403 costs_hidden`).
6. **Ignore** marks a line that is not a payment (an internal transfer, a fee) with a reason;
   **unmatch** undoes a match or an ignore with a reason.
7. **Status.** `reconciled` when every line is matched or ignored; a statement whose lines were
   all kept from earlier statements has none to reconcile and is `reconciled` at once; otherwise `open`, or `unresolved_account` while the account is not known.
   Each change bumps the statement's version (`If-Match` is required on match, optional on ignore
   and unmatch). Events `bank_statement.imported` and `bank_statement.reconciled` carry the
   reference and counts, never amounts; unmatching a reconciled statement reopens it.
8. **The file** is scanned like an upload (`DocumentService.store_bank_statement`) and the
   `BANK_STATEMENT` document is read only by members with `finance:read` (404 for the rest, in
   lists too). A line is kept once per workspace: the dedupe key is unique and inserts skip a
   conflict; the same line twice in one file is one line (as for credits).
9. **Statement checks.** The parsers report `balance_mismatch` when opening balance + credits -
   debits is not the closing balance, `no_currency` / `bad_currency` for debit lines they cannot
   keep.
10. **Record only.** No money moves, nothing is approved or sent (hard rule 2).

## Consequences

- Finance sees a reconciliation status per statement and per line. Column rules per bank for CSV,
  bank feeds and creating bills from fees are separate tickets.
- The parser keeps debits in `ParsedStatement.debits` (and booking dates and balances); `lines`
  and `skipped_debits` are unchanged.
