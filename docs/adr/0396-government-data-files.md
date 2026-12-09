# 0396 · Government data files

- Status: accepted
- Date: 2026-12-09
- Implements: #339 (E10, Build Map BM-180)
- Extends: ADR 0230 (pack framework v2), 0281 (e-invoice references), 0130 (legal entities),
  0075 (files on any record), 0052 (generated documents)
- Screens: INV-02 (invoice detail), SHP-03f (shipment documents); FE #162
- Migration: 0613

## Context

Many governments make traders upload structured files on their portals (e-invoice and e-way bill
JSON, FatturaPA XML, KSeF XML, CFDI…). EximFlow never files anything (hard rule 9; owner decision:
record references only), but it should draft the file from the records so nobody retypes data, and
read the portal's response file back to record the references. The mechanism must be
country-neutral: each country's formats come in pack tickets (India: #340).

## Decision

1. **A kind is a pack fact.** `GovFileKind(PackFact)` (`app/packs/gov_files.py`, pure) carries its
   provenance; the API's `status` is the fact's status, so a format not yet read on a primary
   source shows `to_verify`. An export kind holds a pure `build(inputs, on) -> bytes`; a response
   kind holds a pure `parse(upload) -> rows`. Pure: no DB, no network, no clock.
2. Types live in `app/packs/gov_files.py` (kind, input DTOs, response rows, errors); `base.py`
   gets `gov_file_kinds`, `gov_file_kind(code, on)`, one `keyed_facts` block and one
   `narrowed_to` line.
3. `keyed_facts` yields kinds last as `gov_file:<CODE>` (so the verify report lists kinds to
   verify and no other key moves); `narrowed_to` keeps member-state kinds.
4. **Packs are resolved per record** from its legal entity's country, never the workspace's.
   `GET /kinds` is the union over the workspace's entities; `generate` refuses records whose
   entity pack doesn't declare the kind (`gov_file_kind_not_in_pack`); `import` matches only
   invoices whose entity pack declares it.
5. Response files reach the pack already read: spreadsheets (`xlsx`/`csv`) are read by the core
   (`read_table`) into `headers` and `rows`; JSON/XML kinds parse `data` themselves with stdlib
   `json` or `defusedxml`. Packs never import openpyxl.
6. **Completeness is declarative plus an optional pure check**: `required_fields` are dotted paths
   over `GovFileInput` (`buyer.address.line1`, `lines[].hs_code`) checked generically, plus
   `ref` always; `check(inputs)` adds cross-field rules. `build` runs only when nothing is missing.
7. **One document per run, linked to every record**: stored with `store_generated(own_lineage)`
   and no trade-subject column, then one `file_links` row per record. It never enters
   required-document logic, and share links never expose it.
8. New document type `GOV_FILE` ("Government portal file"), category `regulatory`,
   `we_generate=false`, seeded by 0613; the downgrade retypes stored ones to `OTHER`.
9. **Import outcomes per row**: `applied`, `already_recorded`, `conflict` (a different reference
   is there, or the invoice can't take one: bulk import never overwrites), `not_found`, `invalid`
   (pack-flagged, or the scheme refused it). Each row applies through
   `InvoiceTaxService.record_e_invoice` inside its own savepoint, with the version read under the
   row lock in the same transaction.
10. The identifier is our invoice number (`invoices.ref`); a draft without one is incomplete.
11. An invoice's lines are its shipment's lines, else its sales order's (with the product's HS
    code), else none (`missing: ["lines"]` when a kind needs lines).
    **11a. Only the invoice's own lines.** Lines from a shipment or order are used only when the
    shipment (or order) carries no other invoice that isn't cancelled, they are in the invoice's
    currency (and the shipment's `value_currency`, when set, is too), and their amounts add up to
    `total_amount` within one minor unit of the currency per line (packs state no rounding
    tolerance today, so this is the core's). The shipment's lines are tried first, then the
    order's; if neither reconciles, the record fails completeness with code
    `lines_not_reconciled` and a message saying why, instead of a file with the wrong lines.
12. Permissions through `SubjectAccess`: invoice kinds need `finance:*`, shipment kinds
    `trade:*` (403 by kind), each record must be visible (404). Kind and run lists show only
    record types the caller can read.
13. No `Idempotency-Key` on `generate`: a repeat makes a new run; bytes are content-addressed.
14. No AI: building and parsing are deterministic pack code; nothing to route.
15. Limits: 1–100 records per run; response file ≤ 5 MB and ≤ 1000 rows; kind codes ≤ 48
    characters, UPPER_SNAKE.

**Untrusted response files.** Any exception a pack's `parse` raises on an uploaded file (a
`GovFileFormatError`, a defusedxml refusal of entities, an XML parse error, a `RecursionError`
from deep nesting, a `KeyError`) is answered 422 `gov_file_unreadable`; only the exception's class
is logged, never the content. A response file is parsed with the kind of the first entity pack
(default entity first) that declares the code; each row then applies with the kind as the
matched invoice's own entity pack declares it (its `e_invoice_scheme`). Drafting likewise uses
the kind of the first record's own pack.

**Formula injection.** The core neutralises spreadsheet formulas in generated `csv` and `xlsx`
files (OWASP "CSV injection"): a text cell starting with `=`, `+`, `-`, `@`, a tab or a carriage
return gets a leading `'`; plain numbers (a negative amount) are left as they are.

Error details follow the codebase's problem shape: `details.code` plus `details.records`
(`[{record_id, record_ref, missing, message, code}]`) or `details.reason` for unreadable files.

The import route is registered as an upload path and body limit in `app/main.py`.

## Consequences

- Country tickets add kinds to their pack only; the core, API and FE need no change.
- No code in this path performs network I/O; a test guards it (AC5), and import boundaries keep
  packs pure.
- Other reference kinds (e-way bill numbers, acknowledgements) need a contract first; until then
  a response kind without `e_invoice_scheme` is refused (`gov_file_kind_not_supported`).
