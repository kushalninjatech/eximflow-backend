# EximFlow API plan: what the backend must add to serve every screen

*1 Dec 2026. Maps the 322 screens in [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md) to API endpoints and marks what exists.*

**Baseline:**
- `main` at `009615d` serves **169 routes**. Wave A is merged: shipments, orders, rules/checks, documents, approvals, integrations.
- Seven wave-B branches are in progress:
  - **glue** adds 6 routes.
  - **extraction** adds 7 routes.
  - **payments** has models and a route plan (`docs/plans/M10-payments.md`) but no routes yet.
  - **compose** has the PDF engine and services, no routes yet.
  - **tracking, intake, purser** have models only.
- The route lists were read from each branch's generated OpenAPI.

**Status values in the tables:**

| Status | Meaning |
|---|---|
| `main` | Exists on main and serves the screen as is |
| `change` | Exists on main but needs new fields or behaviour |
| `wip:<branch>` | Built on an in-progress branch |
| `plan:<branch>` | Named in that branch's plan, not built yet |
| `new` | Nobody has started it |

Paths are under `/api/v1`. Phases match the screen inventory (C0–C7 core, P1, P2, AI).

---

## 0. Conventions every new endpoint follows

These already exist on main; new endpoints reuse them:
- cursor pagination (`?cursor=`)
- `group_by` + `show_empty` on lists that have a board view
- `ETag` / `If-Match` on mutable records (412 on conflict, 428 without a precondition)
- `Idempotency-Key` on creates
- RFC 9457 errors
- tenant RLS
- an audit row and a domain event on every write
- role permissions checked in the service

Rules added by this plan:
1. **Records are archived, not deleted.** `DELETE` sets `archived_at` and returns 409 if downstream records depend on it. Transactions are cancelled with `POST …/transitions {to: cancelled, reason}`.
2. **Document-type records** (quotation, proforma, invoice, PO, packing list, SI…) render through one document engine (§10). There is no per-resource PDF endpoint.
3. **Generic sub-resources** (history, files, comments, tasks, messages, exports) take `subject_type` + `subject_id`, so every record page gets them for free (§1).
4. **Path consistency.**
   - Sales-side routes live under `/orders/…` today. Glue's new `POST /sales-orders/{id}/shipments` should move to `/orders/sales-orders/{id}/shipments`.
   - Payment routes follow the payments plan: `/payments` means payments *received*.

---

## 1. Cross-cutting (shared patterns W, shell A, tasks C)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /audit?subject_type=&subject_id=` | Record history | W-06, every History tab | C0 | change (add field-level old→new diff in the response) |
| `GET /activity` | Activity feed | HOM-01, HOM-03 | C0 | main |
| `GET /stream` | Live updates (SSE) | shell, approvals, notifications | C0 | main |
| `GET /search?q=&types=` | Search across records, including BL, container, SB and invoice numbers | SH-03, SH-04 | C0 (lookup) / P1 (page) | new |
| `GET /lookup?ref=` | Open a record by its number (EXP-0418, QT-26-114) | SH-03 | C0 | new |
| `GET /files?subject_type=&subject_id=` | Files on any record | W-07 | C0 | new (generalise documents' links to any subject) |
| `POST /exports` | Export a list (resource, filters, columns, CSV/XLSX) as a job | IMX-03, every list | C0 | new |
| `GET /exports/{id}` | Export status and signed download URL | IMX-01, IMX-03 | C0 | new |
| `GET /exports` | Export history | IMX-01 | C7 | new |
| `GET /notifications` | Notifications for me (cursor, unread filter) | SH-05 | C2 | new |
| `POST /notifications/{id}/read` · `POST /notifications/read-all` | Mark read | SH-05 | C2 | new |
| `GET/PUT /me/notification-preferences` | Channels per event type, daily digest | SH-07 | C2 | new |
| `PATCH /me` | Profile: name, phone, time zone, language | SH-07 | C0 | new (`GET /me` exists) |
| `PUT /me/signature` | Upload signature image used on documents | SH-07 | C0 | new |
| `GET /tasks?assignee=&status=&due_before=&subject_type=&subject_id=` | My tasks and team tasks across records | TSK-01 | C2 | new (today tasks exist only under a shipment) |
| `POST /tasks` · `PATCH /tasks/{id}` · `DELETE /tasks/{id}` | Tasks on any record | TSK-02, SHP-03k | C2 | change (generalise `/shipments/{id}/tasks`) |
| `GET/POST /comments?subject_type=&subject_id=` · `PATCH/DELETE /comments/{id}` | Notes with @mentions | W-08 | P1 | new |
| `POST /interactions` · `GET /interactions?subject…` | Log a call, meeting or follow-up | ENQ-05, INB-05 | C1 | new |
| `POST /{resource}/bulk` | Bulk archive, assign or set a field on selected ids | W-14 | P1 | new |
| `GET /calendar?from=&to=` | Deadlines across modules (cut-offs, LC, realisation, expiries) | CAL-01 | P1 | new (`/shipments/calendar` covers shipments only) |
| `GET/POST /playbooks` · `PATCH/DELETE /playbooks/{id}` · `POST /shipments/{id}/playbooks/{pid}/apply` | Task templates | TSK-03, TSK-04 | P1 | new |

## 2. Access, workspace and settings (A, B, Q)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `POST /webhooks/clerk` | Sign-up provisions the workspace, users and memberships | ACC-01–04 | C0 | main |
| `GET /me` · `GET /workspace` · `PATCH /workspace` | Current user and company | SET-02, ONB-01 | C0 | change (add legal name, trade name, registered address, signatories, fiscal year, logo and letterhead keys) |
| `PUT /workspace/logo` · `PUT /workspace/letterhead` | Upload brand images | SET-02, TPL-02 | C0 | new |
| `GET /me/workspaces` | Workspace switcher | ACC-05 | P1 | new |
| `GET /workspace/members` · `PATCH /workspace/members/{id}` | Users, role, approval limit | SET-06 | C0 | main |
| `DELETE /workspace/members/{id}` | Remove a user | SET-06 | C0 | new |
| `GET/POST /workspace/invitations` · `DELETE /workspace/invitations/{id}` | Invite and revoke (through the AuthProvider port to Clerk) | SET-06, ONB-03, ACC-03 | C0 | new |
| `GET /registrations` · `POST` · `PATCH/DELETE /registrations/{id}` | IEC, GSTIN, AD codes, LUT, RCMC, AEO with expiry; validated by country pack | SET-03, ONB-01, CUS (LUT) | C0 | new |
| `GET /bank-accounts` · `POST` · `PATCH/DELETE /bank-accounts/{id}` | Company bank accounts (current, EEFC, AD code); default for PI and invoices | SET-04, ONB-02 | C0 | new |
| `GET/POST /locations` · `PATCH/DELETE /locations/{id}` | Branches, factories, warehouses | SET-05 | P1 | new |
| `GET /roles` | Default roles and their permissions | SET-07 | C0 | new |
| `POST /roles` · `PATCH/DELETE /roles/{id}` | Custom roles, field-level hiding | SET-07 | P1 | new |
| `GET/PUT /settings/approval-limits` | Limits by role, margin floor, payment thresholds | SET-08, QUO-07 | C0 | new (only per-member limits exist) |
| `GET /numbering-series` · `PUT /numbering-series/{key}` · `GET …/preview` | Numbering | SET-09 | C0 | main |
| `GET/POST /payment-terms` · `PATCH/DELETE /payment-terms/{id}` | Reusable structured payment terms (advance %, LC, days) | SET-10, QUO-02, SO-02a | C1 | new |
| `GET/POST /master-lists/{kind}` | Custom units, package types, ports | SET-10 | P1 | new |
| `GET /country-packs` · `GET /country-packs/{code}` | Enabled packs and their effective-dated parameters (realisation period, rates) | SET-11 | C6 | new (pack data exists in code) |
| `PUT /workspace/country-packs` | Enable destination packs | SET-11 | C6 | new |
| `GET /billing` · `GET /billing/invoices` | Plan, seats, invoices | SET-16 | C0 | new (billing provider not chosen) |
| `POST /workspace/deletion-request` | Delete the workspace, keeping statutory records | SET-17 | P1 | new |
| — | Security (2FA, sessions) | SET-15 | C0 | no API: Clerk's own components |

## 3. Parties (D)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET/POST /parties` · `GET/PATCH/DELETE /parties/{id}` | Party CRUD | PTY-01–03 | C0 | change (validate `tax_ids` with the country pack; add terms fields: Incoterm, payment term id, preferred language; `group_by` for board) |
| `…/addresses` · `…/contacts` (CRUD) | Addresses and contacts | PTY-03b/c, PTY-04/05 | C0 | main |
| `GET/POST /parties/{id}/bank-accounts` · `PATCH/DELETE …/{bank_id}` | Party bank accounts | PTY-03d, PTY-06 | C0 | new |
| `POST /parties/{id}/bank-accounts/{bank_id}/verify` | Second-person verification (verifier ≠ editor; any change resets it) | PTY-07 | C0 | new |
| `GET /parties/{id}/summary` | Counts and totals: open orders, shipments in transit, receivables, last contact | PTY-03a, PTY-03g/h | C1 | new |
| `GET/POST /parties/{id}/document-requirements` · `PATCH/DELETE …/{rule_id}` | Per-buyer document rules feeding the shipment checklist | PTY-03f, PTY-08 | C2 | new |
| `POST /parties/{id}/merge {into_party_id}` | Merge duplicates and re-point records | PTY-09 | P1 | new |
| `GET/POST /parties/{id}/screenings` | Sanctions/denied-party screening log | PTY-10, SCR-01 | P1 | new |
| `GET/POST /parties/{id}/credit-limits` · `PATCH …/{id}` · `GET /parties/{id}/exposure` | Credit limits and exposure check | PTY-11, SO-08 | P1 | new |
| `GET /parties/{id}/memory` · `POST /memory/{id}/confirm, /reject` | AI-learned facts | PTY-12 | AI | wip:purser (memory store, no routes) |

## 4. Products and pricing (E)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET/POST /products` · `GET/PATCH/DELETE /products/{id}` | Product CRUD | PRD-01–03a | C1 | change (customs description, CAS no., grade, images; group_by) |
| `GET/PUT /products/{id}/dangerous-goods` | DG data | PRD-03d | C1 | main |
| `POST /products/{id}/duplicate` | Duplicate as a variant | PRD-03 | C1 | new |
| `GET/PUT /products/{id}/classifications/{country}` | National tariff codes, export policy and incentive rates per pack | PRD-03b | C1 | new |
| `GET/PUT /products/{id}/units` | Unit conversions | PRD-03c | C1 | new |
| `GET/POST /products/{id}/packings` · `PATCH/DELETE …/{packing_id}` | Packing configurations | PRD-03c, PRD-04 | C1 | new |
| `GET /products/{id}/price-history` | Past quotation and order prices by buyer | PRD-03h | C1 | new |
| `GET /reference/hs` | WCO HS search | PRD-05 | C1 | main |
| `GET /reference/tariff/{country}?q=` | National tariff lines (ITC-HS 8, HTS 10, CN 8…) | PRD-05 | C1 | new |
| `GET/POST /products/{id}/specs` · `PATCH/DELETE …` | Specifications for CoA | PRD-03e, PRD-06 | P1 | new |
| `GET/POST /products/{id}/suppliers` · `PATCH/DELETE …` | Approved suppliers | PRD-03g | P1 | new |
| Certificates and SDS | Product certificates with expiry | PRD-03f | P1 | via `/files` (§1) + expiry field |
| `GET/POST /price-lists` · `GET/PATCH/DELETE /price-lists/{id}` | Price lists | PRL-01/02 | C1 | new |
| `PUT /price-lists/{id}/lines` | Replace lines (grid save) | PRL-02 | C1 | new |
| `POST /price-lists/{id}/bulk-update` · `POST /price-lists/{id}/clone` | Bulk price change, clone | PRL-03/04 | C1 | new |
| `GET /price-lists/lookup?product=&buyer=&date=&qty=` | Price to pre-fill a quotation line | QUO-02 | C1 | new |

## 5. Sales (F)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /orders/pipeline` | Enquiries, quotations and orders by stage with counts and value | SAL-01 | C1 | new |
| `/orders/requirements` CRUD + `/transitions` | Enquiries | ENQ-01–04 | C1 | main |
| `POST /orders/requirements/{id}/quotation-draft` | Pre-filled quotation from history | ENQ-06 | C1/AI | main |
| `/orders/quotations` CRUD + `/revise` `/accept` `/reject` `/transitions` | Quotations | QUO-01/02/05/09 | C1 | main |
| `GET/PUT /orders/quotations/{id}/cost-sheet` | Cost elements, FX, incentives, margin | QUO-03 | C1 | new (pricing engine exists inside quotation pricing) |
| `POST /costing/calculate` | Stateless Incoterm ladder (EXW → DDP) and reverse calculation | QUO-03 | C1 | new |
| `GET /orders/quotations/{id}/versions` | Revision chain | QUO-05 | C1 | new (chain exists via `supersedes_id`) |
| `GET /orders/quotations/{id}/diff?against=` | Version diff | QUO-06 | P1 | new |
| `POST /orders/quotations/{id}/margin-approval {decision, note}` | Approve a margin below the floor (role-checked) | QUO-07 | C1 | new |
| `POST /orders/quotations/{id}/responses` | Buyer's counter-offer per line | QUO-08 | C1 | new |
| `/orders/sales-orders` CRUD + `/transitions` | Sales orders | SO-01/02 | C1 | main |
| `POST /orders/sales-orders/{id}/amend {changes, reason}` · `GET …/versions` | Versioned amendments | SO-04, SO-02g | C1 | new |
| `POST /orders/sales-orders/{id}/lines/{line_id}/cancel {qty, reason}` | Cancel a line, or short-close | SO-05 | C1 | new |
| `GET /orders/sales-orders/{id}/fulfilment` | Ordered, shipped and balance per line | SO-02b, RPT-03 | C1 | new |
| `POST /orders/sales-orders/{id}/purchase-orders` | Split into supplier POs | SO-07 | C1 | main |
| `POST /orders/sales-orders/{id}/shipments` | Create a shipment from selected lines and quantities | SO-06 | C2 | wip:glue (as `/sales-orders/{id}/shipments`; rename) |
| `GET /orders/sales-orders/{id}/requirements` | Documents required for the order | SO-02c | C2 | new (glue has it per shipment) |
| `POST /orders/sales-orders/{id}/proforma` | Allocate the PI number | PI-01 | C1 | change (also create the proforma document through §10) |

## 6. Purchasing and stock (G)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `/orders/purchase-orders` CRUD + `/transitions` | Supplier POs, acknowledgement and cargo-ready (PATCH) | PO-01/02/04 | C1 | main (check that the acknowledgement date field exists) |
| `GET/POST /outgoing-payments` · `PATCH …/{id}` | Advances and payments to suppliers | PO-05 | P1 | new |
| `GET/POST /goods-receipts` · `GET/PATCH …/{id}` · `POST …/{id}/reverse` | Goods receipt | GRN-01 | P1 | new |
| `GET /stock` · `GET/POST /lots` · `GET/PATCH /lots/{id}` | Stock and lots | STK-01/02 | P1 | new |
| `POST /lots/{id}/allocations` · `DELETE …/{alloc_id}` | Allocate lots to orders or shipments | STK-03 | P1 | new |
| `GET/POST /inspections` · `PATCH …/{id}` | QC and inspection records | QC-01 | P1 | new |
| `/purchasing/rfqs` CRUD + `/quotes` + `/award` | Supplier RFQs | RFQ-01 | P2 | new |

## 7. Shipments (H)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET/POST /shipments` · `GET/PATCH /shipments/{id}` | Shipments, list views, file | SHP-01–03 | C2 | wip:status-tracks (`tracks`, `phase`, `?phase=&ops=&documents=&money=&regulatory=`, `group_by` per track; ADR 0071) · change (parties block: forwarder, CHA, freight terms, insurance responsibility) |
| `POST /shipments/{id}/transitions` · `GET /shipments/{id}/track-changes` | Status changes with guards; status history | SHP-16, SHP-03m | C2 | wip:status-tracks (`{track, to, reason}`, ADR 0071) |
| `GET /shipments/timeline` · `/calendar` · `/map` · `GET /shipments/{id}/timeline` | Views | SHP-01, SHP-03 | C2 | main |
| `/shipments/{id}/lines` CRUD | Cargo lines | SHP-03c, SHP-05 | C2 | main |
| `/shipments/{id}/bookings` list/create/patch + `/confirm` + `PUT …/cutoffs/{kind}` | Booking and cut-offs | SHP-03d, SHP-06/07 | C2 | main |
| `POST /shipments/{id}/bookings/{bid}/rollover {vessel, voyage, etd, reason}` | Roll-over, keeping history | SHP-08 | C2 | new |
| `POST /shipments/{id}/bookings/{bid}/cancel` | Cancel a booking | SHP-06 | C2 | new |
| `/shipments/{id}/containers` list/create/patch + `POST …/contents` | Containers and contents | SHP-03e, SHP-09/10 | C2 | main |
| `DELETE /shipments/{id}/containers/{cid}` · `PATCH/DELETE …/contents/{content_id}` | Remove a container, re-allocate cargo | SHP-09/10 | C2 | new |
| `POST /shipments/{id}/containers/{cid}/vgm {method, weights, signatory}` | VGM calculation; creates the VGM declaration document | SHP-12 | C2 | new |
| `GET/PUT /shipments/{id}/packing-list` · `POST …/packing-list/finalize` | Package ranges, weights, CBM, marks, batches; totals | SHP-11 | C2 | new (needs a packages table) |
| `GET/POST /shipments/{id}/transport-documents` · `PATCH …/{tid}` | BL/AWB record | SHP-14 | C2 | new |
| `POST …/transport-documents/{tid}/approve-draft` · `/issue` · `/release` | BL draft → issued → released | SHP-14 | C2 | new |
| `/shipments/{id}/milestones` list/create | Milestones | SHP-03h, SHP-15 | C2 | change (add PATCH and DELETE; ETA revision history) |
| `GET /shipments/{id}/requirements` · `POST …/refresh` · `POST/DELETE …/{code}/waive` | Required documents checklist | SHP-03f | C2 | wip:glue |
| `POST /shipments/{id}/requirements` · `PATCH …/{code}` | Add a manual requirement; set owner and due date | DOC-12 | C2 | new |
| `GET /shipments/{id}/summary` | Header data across tracks: documents %, money, regulatory | SHP-03, SHP-03a | C2 | new |
| `POST /shipments/{id}/split` · `POST /shipments/merge` · `POST /shipments/{id}/duplicate` | Split, merge, clone | SHP-17, SHP-22 | P1 | new |
| `GET/POST /shipments/{id}/trips` · `PATCH …/{trip_id}` | Inland transport | SHP-18 | P1 | new |
| `GET/POST /shipments/{id}/freight-quotes` · `PATCH …` · `POST …/{qid}/select` | Freight quote comparison → booking | SHP-19 | P1 | wip:tracking (freight model only) |
| `GET /shipments/{id}/tracking-events` · `POST /webhooks/tracking/{provider}` | Carrier tracking | SHP-03h | P2/AI | wip:tracking (model only) |
| `POST /share-links` · `DELETE /share-links/{id}` · `GET /public/shares/{token}` | Read-only share link | SHP-21, POR-01 | P1 | new |

## 8. Customs (J)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET/PUT /shipments/{id}/customs-job` | CHA, documents sent, charges | CUS-02 | C4 | new |
| `POST /shipments/{id}/customs-job/checklists` | Upload a CHA checklist version (a document) | CUS-03 | C4 | new |
| `POST /shipments/{id}/customs-job/checklists/{v}/decision {approve or return, corrections}` | Approve or return the checklist | CUS-03 | C4 | new |
| `GET /customs-declarations?type=&status=&shipment=` | Register (shipping bills; later BoE and others) | CUS-01 | C4 | new |
| `POST /customs-declarations` · `GET/PATCH /customs-declarations/{id}` | Declaration record; the country pack validates its fields (SB: port, type, FOB FC/INR, rate, LUT/IGST, line scheme flags) | CUS-04, CUS-06, CUS-07 | C4 / P1 / P2 | new |
| `POST /customs-declarations/{id}/events {kind: leo, egm, ooc or amendment; date; ref}` | LEO, EGM, out-of-charge | CUS-05 | C4 | new |

## 9. Letters of credit and bank (K)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /letters-of-credit` · `GET /letters-of-credit/{id}` | Register and record | LC-01, LC-03 | C4 | main |
| `POST /letters-of-credit` | Create | LC-02 | C4 | change (accept structured fields as well as MT700 text) |
| `PATCH /letters-of-credit/{id}` · `POST …/transitions {to: closed, cancelled or expired}` | Edit terms, close | LC-03a | C4 | new |
| `/letters-of-credit/{id}/amendments` list/create + accept/reject | Amendments | LC-03d, LC-05 | C4 | main |
| `GET/PUT /letters-of-credit/{id}/scrutiny` | Clause-by-clause decision and comment | LC-03c, LC-04 | C4 | new |
| `POST/DELETE /letters-of-credit/{id}/links` | Link to sales orders and shipments | LC-06 | C4 | new |
| `GET /letters-of-credit/{id}/utilisation` | Drawings, balance, tolerance | LC-03e | C4 | new |
| `GET/POST /bank-submissions` · `GET/PATCH /bank-submissions/{id}` · `POST …/transitions` | Bills under LC, D/P, D/A or direct; FBN; status | BNK-01/02, LC-03f | C4 | new |
| `POST /bank-submissions/{id}/discrepancies` · `PATCH …/{did}` | Bank discrepancies and resolution | BNK-03 | C4 | new |
| `POST /bank-submissions/{id}/acceptance {date, maturity, ref}` | Acceptance and maturity | BNK-04 | C4 | new |
| `/bank-facilities` CRUD + `/drawdowns` | Packing credit, PCFC, discounting | BNK-05 | P2 | new |

## 10. Documents and templates (I, U)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /document-types` · `GET /canonical-fields` | Catalogues | DOC-02/03 | C2 | main |
| `GET/POST /documents` · `GET /documents/{id}` · `…/download` · `…/pages/{n}.png` · `…/render` | Upload, list, view | DOC-01/02/05 | C2 | main |
| `GET/PATCH /documents/{id}/fields…` · `POST …/confirm` | Key fields entered or confirmed by hand | DOC-05 | C2 | main |
| `PATCH /documents/{id}` · `DELETE /documents/{id}` | Edit metadata (type, number, date, issuer, links); archive | DOC-02, DOC-05 | C2 | new |
| `POST /documents` with any `subject_type/subject_id` | Attach to parties, products, LCs and invoices, not only shipment/SO/PO | W-07, PTY-03i | C0 | change |
| `POST /documents/{id}/review` | Mark reviewed | DOC-05 | C2 | wip:glue |
| `POST /documents/generate {type, subject, template}` | Create a generated document from record data | DOC-03, every PRN-* | C1 (quote, PI, PO) / C2 (PL, SI, VGM) / C3 (rest) | wip:compose (services built, no routes) |
| `GET/PUT /documents/{id}/data` | Data and logged overrides behind the editor | DOC-04 | C3 | wip:compose |
| `GET /documents/{id}/preview` | Live HTML/PDF preview | DOC-04, QUO-04, PI-02, PO-03 | C1 | wip:compose |
| `POST /documents/{id}/finalize` · `POST /documents/{id}/revise {reason}` | Lock; new version | DOC-06/07 | C3 | wip:compose (finalize service) |
| `GET /documents/{id}/versions` · `GET …/diff?against=` | Version history and diff | DOC-08 | C3 | new |
| `GET /shipments/{id}/consistency` | Field-by-field matrix across invoice, PL, BL, LC and SB | DOC-09 | P1 | wip:compose (matrix service) + extraction (`POST /shipments/{id}/check`) |
| `/document-sets` CRUD + `POST …/{id}/merge` | Bundle and merge PDFs | DOC-10 | P1 | new |
| `/courier-dispatches` CRUD | Courier record | DOC-11 | P1 | new |
| `GET /templates` · `GET/PUT /templates/{doc_type}` · `POST /templates/{doc_type}/preview` | Letterhead, defaults, declarations per document type | TPL-01/02 | C1 | new (compose has the sandboxed template engine) |
| `/templates/{doc_type}/variants` CRUD | Per-buyer variants | TPL-03 | P1 | new |
| `POST /documents/{id}/extract` · `GET …/extraction` · `/extraction/thresholds…` | AI reading | DOC-13 | AI | wip:extraction |

## 11. Money (L)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /payments/summary` | Overview numbers | PAY-01 | C5 | plan:payments |
| `GET/POST /invoices` · `GET /invoices/{id}` | Invoices | INV-01/02 | C5 | plan:payments |
| `PATCH /invoices/{id}` · `POST /invoices/{id}/finalize` · `POST /invoices/{id}/transitions {cancel}` | Edit draft, lock, cancel | INV-02 | C5 | new (not in the payments plan) |
| `GET/POST /invoices/{id}/notes` · `PATCH …/{note_id}` | Credit and debit notes | INV-03 | C5 | new (not in the payments plan) |
| `GET/POST /payments` · `GET /payments/{id}` | Payments received | RCP-01/02 | C5 | plan:payments |
| `GET /payments/{id}/suggestions` · `POST /payments/{id}/allocate` | Allocation, including suggested matches | RCP-03 | C5 | plan:payments |
| `DELETE /payments/{id}/allocations/{aid}` | Undo an allocation | RCP-03 | C5 | new |
| `POST /payments/statements` | Upload a bank statement (CSV, MT940) | RCP-02 | C5 | plan:payments |
| `GET /payments/ageing?group_by=buyer&currency=` | Ageing buckets in FC and base | AGE-01, RPT-06 | C5 | new (the engine exists on the branch; route not in the plan) |
| `GET /reminders` · `POST /invoices/{id}/reminders` | Due and overdue list; create a reminder | REM-01 | C5 | plan:payments (create) / new (list) |
| `GET/PUT /payments/settings` | Bank charges tolerance, reminder ladder | SET (money) | C5 | plan:payments |
| `GET/POST /fx-rates` · `PATCH/DELETE /fx-rates/{id}` | Exchange rates | FX-01 | C5 | plan:payments (GET/POST) / new (edit) |
| `/fx-contracts` CRUD + `/utilise` `/rollover` `/cancel` | Forward contracts | FX-02 | P1 | new |
| `/vendor-bills` CRUD + `/allocations` | Costs and vendor bills | CST-01/02 | P1 | new |
| `GET /shipments/{id}/margin` | Costed vs actual | MRG-01, RPT-12 | P1 | new |

## 12. Realisation, incentives and licences (M)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /realisation` · `POST /realisation/{id}/stages` | Register; record stages (FIRA, e-BRC) | RLS-01, RLS-04 | C6 | plan:payments |
| `GET/POST /irms` · `POST /irms/{id}/allocations` | Inward remittances and mapping to SB/invoices | RLS-02/03 | C6 | new |
| `POST /ebrcs/import` | Upload the DGFT e-BRC file | RLS-04 | C6 | new |
| `GET/POST /realisation-requests` · `PATCH …/{id}` | Extension, write-off and reduction requests (letter through §10) | RLS-05 | P1 | new |
| `GET/POST /incentives` · `PATCH /incentives/{id}` | RoDTEP, drawback, IGST refund claims | INC-01/02 | C6 | plan:payments |
| `/scrips` CRUD + `/transfer` `/utilise` | RoDTEP scrips | INC-03 | P1 | new |
| `/licences` CRUD + `GET/POST /licences/{id}/links` | AA/EPCG entitlements, obligations, links to SB/BoE lines | LIC-01–03 | P1 | new |
| `GET /compliance/calendar` | Renewals and obligations due | CMP-01 | P1 | new |

## 13. Messages and inbox (N)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /inbox/threads` · `GET /inbox/threads/{id}` · `POST …/link` · `GET /inbox/messages/{id}/body` | Inbox | INB-01–03 | C3 | main |
| `PATCH /inbox/threads/{id}` | Assign, archive, mark read | INB-01 | C3 | new |
| `POST /messages` | Send email or WhatsApp from any record: contacts, template, attachments, `send_at`. Goes through the outbox; a person sending counts as approval | MSG-01 | C3 | new (glue built the real Composio sender) |
| `GET /messages?subject_type=&subject_id=` | Communication log per record | SHP-03l, PTY-03j | C3 | new |
| `POST /inbox/threads/{id}/replies` | Reply by hand | INB-04 | C3 | new |
| `POST /inbox/messages/{id}/attachments/{aid}/save {subject}` | Save an attachment as a document on a record | INB-02 | C3 | new |
| `GET/POST /message-templates` · `PATCH/DELETE …/{id}` · `POST …/{id}/render {subject}` | Message templates with merge fields | MSG-02 | C3 | new |
| `POST /outbox/{id}/undo` | Undo window | MSG-01 | C3 | main |

## 14. Home, reports, data (C, O, P)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `GET /operations/summary` | Cut-offs today, at-risk shipments, tasks due, pending documents, deadlines, receivables | HOM-01/02 | C2 | new |
| `GET /reports` | Report catalogue | RPT-01 | C7 | new |
| `GET /reports/{key}?filters&group_by&cursor` | Report data: order-book, shipment-register, pending-documents, ageing, realisation, incentives, export-register (C7); lc, sales, margin, freight, licences (P1) | RPT-02–14 | C7 / P1 | new |
| `POST /exports {report: key}` | Report to XLSX/PDF | RPT-02 | C7 | new (§1) |
| `/saved-views` CRUD | Saved report views | RPT-02 | C7 | main (reuse with `page=report:<key>`) |
| `/report-schedules` CRUD | Scheduled email | RPT-15 | P1 | new |
| `GET/POST /imports` · `GET /imports/{id}` · `POST …/confirm-mapping` | Import wizard | IMX-02 | C0 | change (add kinds: contacts, price lists, open orders, shipments, invoices, realisation entries, LCs) |
| `GET /imports/{id}/rows?status=invalid` · `PATCH /imports/{id}/rows/{n}` | Fix invalid rows in the UI | IMX-02 | C0 | new |
| `GET /imports/templates/{kind}` | Download an import template | IMX-02 | C0 | new |
| `GET /integrations` · `POST …/connect, …/sync` · `DELETE …` | Integrations | SET-13 | C3 | main |
| `GET /integrations/tally` · `GET/PUT …/mappings` · `GET …/sync-log` · `POST …/sync-log/{id}/retry` | Tally status, voucher mapping, errors | TLY-01 | C7 | new |
| `POST /bridge/tally/register` · `GET /bridge/tally/jobs` · `POST /bridge/tally/jobs/{id}/result` | Endpoints the Windows Tally bridge calls (scoped API key) | TLY-01 | C7 | new |

## 15. Risk, claims, portals (R, S)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `/claims` CRUD + `/transitions` + `/settlement` | Claims | CLM-01/02 | P1 | new |
| `/insurance-policies` CRUD · `/insurance-declarations` CRUD | Policies and per-shipment declarations | INS-01 | P1 | new |
| `/workspace/external-users` CRUD | CHA, forwarder, buyer and supplier accounts with record-level access | POR-02–06 | P2 | new |
| `GET /portal/shipments` · `POST /portal/shipments/{id}/documents` · `POST /portal/shipments/{id}/milestones` · `GET /portal/orders` · `POST /portal/purchase-orders/{id}/acknowledge` | Portal APIs scoped to the external user | POR-02–06 | P2 | new |

## 16. AI layer (T)

| Endpoint | Purpose | Screens | Phase | Status |
|---|---|---|---|---|
| `/approvals` list/get/approve/reject · `/automations` · `PUT …/policy` | Approvals and automations | AI-02–06 | AI | main |
| `/rule-suggestions` CRUD + accept/reject | Rule suggestions | AI-08 | AI | main |
| `POST /purser/conversations` · `GET /purser/conversations` · `POST …/{id}/messages` (streams over `/stream`) | Purser | AI-01 | AI | wip:purser (planner and tools, no routes) |
| `POST /ai/drafts {kind, subject}` | "Draft with AI": returns a filled form payload, saves nothing | AI-09 | AI | new |
| Intake (webhook-driven, no new routes) | Inbox classification and linking | INB-06 | AI | wip:intake |

---

## 17. Totals

Counts are per method + path (`PATCH/DELETE /x/{id}` = 2). "CRUD" counts as 5 (list, create, get, update, archive), so treat the totals as close estimates.

| Status | Endpoints |
|---|---|
| `main` (serves the screen as is) | 90 |
| `change` (exists, needs work) | 30 |
| `wip:` / `plan:` (on a wave-B branch or in its plan) | 51 |
| `new` | 325 |
| **Total the screens need** | **≈ 496** |

New endpoints by phase:

| Phase | New endpoints |
|---|---|
| C0 | 32 |
| C1 | 42 |
| C2 | 32 |
| C3 | 12 |
| C4 | 24 |
| C5 | 8 |
| C6 | 7 |
| C7 | 12 |
| **Core v1 (C0–C7)** | **169** |
| P1 | 132 |
| P2 | 23 |
| AI | 1 |

Main's other 49 routes (health, reference data, webhooks, AI governance, check engine internals) serve no screen directly or overlap rows above.

**Biggest new backend areas** (new tables, not just routes):
- Company registrations and bank accounts; party bank accounts with verification.
- Price lists, packing configurations, product classifications.
- Cost sheets.
- Packing list packages; transport documents; customs jobs and declarations.
- LC scrutiny and links; bank submissions.
- Notifications; generic tasks, files, comments and exports.
- Message templates and the outbound composer; reports.
- Tally bridge jobs.

**Wave-B branches that already cover core screens:**
- **glue:** shipment from sales order, required documents, Composio sender, FKs.
- **compose:** document generation engine.
- **payments:** invoices, payments received, allocation, FX, realisation, incentives.

**Wave-B branches that are AI-layer work:** extraction, intake, purser and tracking. If D6 ("pause AI until C3") is confirmed, they should be finished to a mergeable state and then paused.
