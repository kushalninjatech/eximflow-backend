# 0095 · The data behind generated documents; finalise, revise, versions and diffs; bills of exchange

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0052 (rendering), 0053 (check and finalize approvals), 0080 (manual twins)
- Implements: API_PLAN §10 data/finalize/revise/versions/diff rows; checklist §4.7 "draft → final
  (locked) → revise with reason; version history and diff"; PRN-08, PRN-09

## Decision

1. **Data and overrides.** A generated document's data is its `ComposeContext` (JSON). A person's
   changes are a map of dotted paths to values over what master data said
   (`generated_documents.overrides`, `base_context` keeps master data). `PUT /documents/{id}/data`
   replaces the whole map (a path left out goes back to master data), needs `If-Match` on the new
   `generated_documents.version`, and is refused on finalised or archived documents.
   - Paths must exist in the data (nothing invented: 422 `override_unknown`), the result must
     validate as a context (422 `override_invalid`), and some are never changed here (422
     `override_path`): the document's type and number, the subject, our own company, letterhead,
     bank and signatory (a changed account on an invoice is how payment fraud works), the LC terms,
     the currency, every amount, unit price, discount and total (fix the order or the shipment so
     every document agrees), the PI number and any record id.
   - Every change is logged in `document_data_overrides` (who, when, path, old → new, reason) and
     audited on the document.
   - A draft is edited **in place**: the same version gets the new bytes (its pages render again).
     Versions are for revisions of finalised documents, not for every save.
   - The document check runs again with master data from `base_context` and the document's
     printed values from what it now prints, so an override of a shared value (consignee,
     quantities) is a finding a person must resolve or accept before finalising — never silently
     accepted. The pending finalize approval stays; its guard reads the live findings.
2. **Finalise** (`POST /documents/{id}/finalize`, new permission `documents:finalize` = the roles
   with `approvals:decide`): a generated document is issued only when the ADR 0053 guard passes
   (no open blocking finding on it, not superseded); a received one when no open blocking finding
   names it (it becomes `approved`). Either way it is **locked** (`locked_at`, `locked_by`). The
   pending "finalize document" approval is closed as approved by that person (feedback and
   earned-autonomy stats as an approval as-is; no outbox item, nothing to carry out). Finalising a
   locked document again returns it unchanged. The Approvals path stays: `approval.finalize_document`
   now also locks (`locked_by` is the approver, empty when a policy decided).
3. **Revise** (`POST /documents/{id}/revise {reason}`): only a finalised generated document; a
   received one is revised by uploading the corrected file as a new version. The new version is
   built from *current* master data, keeps the number and date, carries the overrides that still
   apply (the rest are reported as `dropped_overrides`), is stored as a new row even when the bytes
   are the same (`DocumentService.store_revision`, with `revision_reason`), is checked and
   proposed for finalising like any draft. The finalised version stays locked and kept.
4. **History** (`GET …/versions`): every version with its lock, reason and override count.
   **Diff** (`GET …/diff?against=`, default the version it replaced): generated documents compare
   their data path by path; received ones their key fields (DOC-05). Versions of another document
   are 422.
5. **Bill of exchange and bank covering letter.** A new built-in `DRAFT` (bill of exchange, first
   and second of exchange). The bank covering letter is **one concept, the existing `LC_COVER`
   type** (customs-lc-bank's bank submissions use it too): it was the LC presentation letter and
   now also serves collections (D/P, D/A, CAD), as a collection instruction under URC 522; it is
   refused (409) only when there is neither an LC nor a collection. No second type was added
   (an earlier draft of this ADR had `BANK_COVER`; merged away before release). The registry's
   name becomes "Bank covering letter (LC presentation or collection)"; numbering stays
   `lc_presentation` (LCP/…). Their data (`master.bill`: tenor, drawee, payee, drawn-under,
   collection terms, instructions; `master.enclosures` for the letter: the shipment's current
   documents with default original/copy counts) comes from master data only: LC 42C/42a when there
   is an LC, else the payment method and terms and the buyer; the payee is our default bank
   account of the currency. All of it is editable through the data. Amounts print in words
   (`USD … AND 50/100 ONLY`). Numbering series `bill_of_exchange` (BOE/…).
6. `POST /documents/generate` is unchanged (three other modules call it): regenerating over a
   finalised document still makes a new draft version, and the finalised one stays locked.

## Consequences

- `DocumentEditorService` subclasses `ComposeService` to reuse its render/check/propose steps; a
  rename of those private methods must update both (noted for the other Build 2 modules).
- An override can't be used to invent data for an empty list (a missing container line): fix the
  record.
