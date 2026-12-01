# 0125 · Consistency view: the document check's field matrix as a table, computed live

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0033 (check engine), 0041 (documents → checks glue), 0047 (values waiting for
  review are checked), 0053 (compose checks), 0090 (transport documents), 0098 (customs
  declarations), 0099 (letters of credit), 0025 (cost visibility)
- Implements: DOC-09; API_PLAN §10 `GET /shipments/{id}/consistency`; CORE_PRODUCT_CHECKLIST §4.7
  "side-by-side consistency view (invoice vs PL vs BL vs LC vs SB)"; BUILD_PLAN row 101

## Context

DOC-09 shows a shipment's invoice, packing list, bill of lading, letter of credit and export
declaration side by side, field by field, mismatches highlighted. The check engine already compares
fields across sources, but three builders fed it different matrices: the compose service (generated
documents by what they printed, received ones by vouched-for fields), the AI check workflow, and
`POST /shipments/{id}/check-runs` (received documents' fields plus POL/POD/HS only, so mismatches
with generated documents and records were never recorded). The LC and the export declaration
existed only as records, not as matrix sources.

## Decision

1. **One shipment matrix** (`ConsistencyService`): `MASTER` — the shipment's master data exactly as
   generated documents print it (the compose snapshot, `master_values`, plus Incoterm and shipper;
   the shipment row alone while it has no goods); `BOOKING`; every current document of the
   shipment (`CI`, `PL`, `BL_DRAFT`, …, `#n` for a second of a type) — generated ones by the values
   they printed, received ones by every stored field (values waiting for review included and
   marked `field_status`, as ADR 0047 checks them); the transport document record (SHP-14) filling
   its document's column, or standing as `BL_DRAFT` (draft states) / `BL`/`AWB`/… when no file is
   attached (number, on-board and issue dates, freight terms); the letter of credit as `LC` (20,
   32B, 44E/44F, 45A, 44C as the on-board limit, 31D); the live export declaration(s) as
   `EXPORT_DECL` (number, date, currency, declared value, a single tariff code; the declared value
   counts as `invoice.amount` only when its basis is the shipment's Incoterm, e.g. FOB against an
   FOB invoice, so an FOB value never "mismatches" a CIF invoice).
2. **Computed when asked, nothing stored.** The read loads the matrix in a fixed number of queries
   (products and generated rows batched; the snapshot loader no longer reads products one by one),
   runs the pure engine with the workspace's check rules (starter rules until it has some) and the
   LC terms, and returns `matrix_sha256` so a client can tell when anything changed. It is cheaper
   than a cache to keep correct: a cache per check run would show stale cells after every upload,
   field correction or regeneration.
3. **Cells and flags.** Columns: `MASTER`, `BOOKING`, then the document types in reading order; the
   five core columns (CI, PL, BL, LC, EXPORT_DECL) are always returned (`present: false` when
   missing) so the screen's layout is stable. Rows: the fields at least one document or record
   shows (or a finding names), in reading order (parties, references, transport, goods, values).
   Each cell: displayed value, raw value, document id and version (via the column), evidence
   (`printed:…`, `field:<id> status:…`, `transport_documents.…`, `lc:44C`), status (`ok`,
   `mismatch`, `info`, `missing`, `empty`), worst severity, and flags: rule, severity, role
   (`subject` — the value in question, `reference` — the value it is compared with, `lc` — the
   credit's term), explanation, fix, citation, and the recorded discrepancy (`discrepancy_id`,
   `decision`: open/accepted/dismissed) matched by fingerprint, else by rule + field + document.
   A finding no check run has recorded is counted in `summary.unrecorded`.
4. **Check runs record what the view shows.** `POST /shipments/{id}/check-runs` now builds its
   request from the same matrix (every document, whoever asks), so running the check from DOC-09
   records the discrepancies the screen shows; people decide them with the existing
   accept/dismiss/request-correction endpoints. The compose service keeps its own per-document
   check (ADR 0053); the engine's reconciliation already refuses to "fix" a discrepancy whose
   document a partial run didn't include.
5. **Access.** `trade:read` (every role). Roles that may not see costs (ADR 0025) never get a
   cost-bearing document's column or cells; check runs (`trade:write`) include every document.
   Deterministic, so it works with AI switched off; no model is called.

## Consequences

- A manual check run may now record findings the old glue matrix missed (generated documents,
  records, the LC's on-board limit, the declaration's value), and the shipment's risk follows them.
- The AI check workflow (`/ai-check`) keeps its own collector; aligning it with this matrix is a
  later change (TODO in the plan).
- History "as of a check run" is not served: `GET /check-runs/{id}` still returns that run's
  inputs and findings.
