# 0282 · Retention per record type from pack facts governs workspace deletion

- Status: accepted
- Date: 2026-12-06
- Amends: ADR 0068 ("Deletion (purge)" step 1: which documents are kept and until when), ADR 0230
  §6 (the retention-residency decision it calls "0233"; record-keeping depth in ADR 0127)
- Migration: `0359` (down `0560` on this branch; re-chained at merge)
- Issue: kushalninjatech/eximflow-backend#73 (BM-16, BM-21; GLOBAL_PLAN §5.1 `retention`)

## Context

ADR 0068 kept a deleted workspace's statutory documents for one `RecordRetention` per tenant
country: years from the issue date, one list of document types, `_global` 7 years. ADR 0230 added
per-record-type `RetentionRule` facts with their legal basis and start event, and #218 added the
EU member states' own rows, but nothing read them. So a German workspace kept its customs
declarations 7 years instead of 10 (AO §147), and an EU member state's own row never applied.

## Decision

### 1. The rule (pure: `app/services/retention/rules.py`)

`decide(document_type, direction, record_date, packs, facts) -> RetentionDecision(retain_until,
basis, start_assumed)`:

- Candidates: every `RetentionRule` of every applicable pack that is **in force on the record
  date**, lists the document type in `document_types` (an empty list means records the product
  doesn't hold as documents) and has no direction or the document's direction. With the
  direction unknown, rules of both directions apply.
- The candidate whose period **ends latest** wins; on a tie an exact start beats an assumed one,
  then the basis sorts. `basis` is `<pack code>:<rule code>[:<member state>]`
  (`IN:BOOKS_OF_ACCOUNT`, `EU:ACCOUNTING_VOUCHERS:DE`).
- No candidate: the **default**, 10 years from the end of the record's calendar year, basis
  `default` (GLOBAL_PLAN G1). It replaces `_global`'s 7 years from issue for deletion.
- Statutory records (`retained_types`): `TRADE_RECORD_TYPES`, the types a pack's legacy
  `record_retention` lists, and the types its retention rows list. Other documents (a safety data
  sheet, a quality certificate, a draft packing list no pack names) are deleted with the
  workspace, as before.
- **Deviation from "unknown record type means keep".** The ticket's default ("no rule → 10 years
  from the end of the calendar year") applies to every *statutory* type no row covers, not to
  every document type. Keeping every document for 10 years would turn a workspace deletion
  (an erasure request, ADR 0068) into a 10-year hold on records no law requires, and ADR 0068's
  existing test (`test_workspace_delete.py`, a statutory invoice kept, the MSDS deleted) states
  that product rule; changing it needs an owner decision. The exclusion rule is therefore the
  list above: a type is kept when `TRADE_RECORD_TYPES` or a pack names it. A pack that needs a
  further type kept adds it to a retention row (`document_types`), which makes it statutory
  everywhere that pack applies.

### 2. Start events (`app/services/retention/dates.py`)

Exact: `ISSUE`, `INVOICE_DATE` (the record date: issued, else received, else created);
`END_OF_CALENDAR_YEAR`; `END_OF_FISCAL_YEAR` (the close of the legal entity's fiscal year,
`fiscal_year_start_month`); `EXPORT` (the latest exit date of the shipment's export declarations,
else, for an export, the latest on-board date of its transport documents); `IMPORT_ENTRY` (the
import declaration's date); `CUSTOMS_CLEARANCE`; `DECLARATION_ACCEPTANCE` (the declaration date).

Assumed (`start_assumed = true`, stored and shown), never earlier than the legal start:

- `TIME_OF_SUPPLY`, `EARLIER_OF_INVOICE_OR_PAYMENT` (at or before the record's own date): the end
  of the record's fiscal year.
- `ANNUAL_RETURN_DUE`, `FILING_DEADLINE`, `END_OF_TAX_YEAR`, `TRANSACTION_END`, `CLAIM_PAYMENT`
  (`dates.LATER_EVENTS`: they come **after** the fiscal year closes), and the customs events above
  when their date isn't held (the goods may leave or enter in the next fiscal year): **one year
  after** the end of the record's fiscal year (`LATER_EVENT_MARGIN_YEARS`). Starting these at the
  fiscal year's end would end the period before the law allows (KR corporate tax: 5 years from the
  filing deadline, about 3 months after the close; IN GST: 72 months from the annual return due
  31 December after the close; SA VAT; AE corporate tax). A year covers every annual return and
  filing deadline in the packs; it over-approximates, which is the safe side for an irreversible
  deletion.
- Either way the start is never before a trade date held for the record (exit, entry, clearance,
  acceptance): the latest of them wins.

Years are added whole; a period starting on a month's last day ends on a month's last day (never
shorter).

### 3. Which packs apply to a document

- The legal entity's pack: the entity of the document's shipment, else of its sales or purchase
  order, else the workspace's default entity, else the workspace's country. An EU member state
  resolves to the EU pack narrowed to it (union rows plus its own; the longest wins).
- For a **customs record** (document type category `customs`): also the packs of the countries of
  the shipment's customs declarations that aren't cancelled (either direction: the document may
  be either declaration). The entity's own decision is the floor: a declaration country's rule can
  keep a record longer, never shorter (a pack that states nothing is not "no rule", ADR 0230).
- Direction: the shipment's, else the sales or purchase order's, else unknown.

### 4. Decided once, stored per document

- `POST /workspace/deletion-request` decides every current statutory document and stores
  `documents.retain_until`, `retention_basis` (varchar 120) and `retention_start_assumed`
  (migration 0359; `retain_until` exists since 0031), so the purge never recomputes against pack
  data changed in between. Cancelling clears them; a new request decides afresh.
- The purge decides only documents added since the request, keeps those whose `retain_until` is
  today or later (unlinked, file kept), and deletes everything else.
- The retention purge removes a document only when `retain_until < today` (kept through its
  date); its timer is due the day after the latest `retain_until`. A file shared by content with a
  document still retained stays. Every step stays idempotent.
- `GET`/`POST /workspace/deletion-request` gain `retention_summary`: one line per document type
  with `count`, `retain_until_max`, the `basis` of the document kept longest and `start_assumed`
  (any of them assumed). `retention_basis` (the legacy `record_retention` text) stays as the
  summary sentence.

### 5. Coverage (ADR 0127)

The record-keeping depth in `app/packs/coverage.py` now describes what deletion does: **standard**
with the pack's retention rows listing document types ("Per record type: ..."), else **basic**
("The default rule applies"). `CountryPack.record_retention` stays for the summary text and the
retained types; nothing else reads it.

## Consequences

- DE: customs declarations 10 years and invoices 8 years from the end of their calendar year
  (`EU:BOOKS_AND_CUSTOMS_DOCUMENTS:DE`, `EU:ACCOUNTING_VOUCHERS:DE`). IN: invoices 8 financial
  years from the close of the fiscal year (`IN:BOOKS_OF_ACCOUNT`; GST's 72 months from the annual
  return, assumed, is shorter).
- Records no row covers are kept longer than before (10 years from the end of the calendar year
  instead of 7 from issue). A pack row shorter than the old `record_retention` shortens a record's
  retention, because the row is the sourced fact. On the packs at the time of writing (a record
  dated 2026-06-01, fiscal years starting in January or April), these are shorter than the old
  rule:
  - **AE**: trade records under `AE:CORPORATE_TAX_RECORDS` (assumed start) end 2034-12-31 or
    2035-03-31, against 2035-06-01 (7 years from issue).
  - **MX**: insurance certificates and letters of credit under `MX:CUSTOMS_RECORDS` (5 years,
    assumed start) end 2032-12-31 or 2033-03-31, against 2036-06-01 (10 years from issue).
  - **TR**: trade records under `TR:TTK_COMMERCIAL_RECORDS` (10 years from the end of the calendar
    year, exact, as the law says) end 2036-12-31, against 2037-06-01 (the old 11 years from issue).
  - **ZA**: `ZA:EXPORT_PROOF` (purchase orders, exact) ends 2031-12-31, and the customs and tax
    rows (assumed start) end 2032-12-31 or 2033-03-31, against 2033-06-01 (7 years from issue).
  - **KR** and **SA** are no longer shorter once later events take the one-year margin
    (`KR:TAX_RECORDS` 2033-03-31, `SA:VAT_RECORDS` 2034-03-31 for an April fiscal year).
  These are for the pack owners to review against their sources.
- Assumed starts are approximations; they are flagged per document and in the summary so a person
  can see them. Where the product later holds the real event (annual-return due dates, claim
  payment), `dates.py` gains it and the flag goes.
- Residency (`residency` facts, cells) is untouched here (#74 and the residency UI ticket).
