# EximFlow frontend: operational-capability audit

Repo: `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-frontend`, branch `feat/mvp-screens`, HEAD `e306d5f` (2026-12-01). Static code reading only; no dev server was run and no files were changed.

**Note on a moving tree:** while this audit ran, another process added uncommitted files: `components/views/{board,calendar,timeline,view-tabs}.tsx` (generic views, including a `BoardMove` type that looks like drag-and-drop), `components/search/find.tsx` (a Cmd/Ctrl+F `FindProvider`, already wired into `app/providers.tsx`), `components/ui/combobox.tsx` and `lib/dates.ts`. No route uses the views or the combobox yet. This audit covers the committed screens.

---

## 0. TL;DR

- **The data layer is mock-only today.** `lib/api/core/config.ts` picks `mock` unless `NEXT_PUBLIC_API_MODE=http`, and there is no `.env.local`, only `.env.example` with `mock`. Every write changes in-memory module state and **is lost on reload**. The only things kept in localStorage are view preferences.
- **The product is a review console for AI output, not a back-office system.** Users can manually create only four business records: **Shipment** (8-field dialog), **Rule pack / rule**, **Payment receipt** against an existing invoice, and **Team invite**. Nothing can be deleted except a rule-pack rule (and disconnecting an integration). No business record has an edit form after it is created, except Settings records (company, limits, numbering, role).
- **Every trade document (quotation, PI, commercial invoice, packing list, shipping instructions, BL, buyer update, reply email) is made only as an AI draft.** You can't author, edit fields, preview, print or download any of them. "Generate doc pack" flips checklist statuses and adds a stub approval reference (`lib/api/shipments/index.ts:322-344`).
- **In mock mode, cross-module approvals are broken.** Only Document review's correction request writes into the Approvals store (`lib/api/documents/mock-state.ts:2` → `createCorrectionRequestMock`). Shipment "Share with buyer" and "Generate doc pack", Orders quotation/PI/message drafts, and Inbox reply drafts all invent `approval_id`s that the Approvals store doesn't hold. Their toast "Review" links open `/approvals?id=…`, which shows "This approval doesn't exist" (`components/approvals/approvals-screen.tsx:58,162`).
- **Mock stores don't share data.** Operations home (`lib/api/operations/fixtures.ts`) and nav counts (`lib/api/me/index.ts:22`, which hard-codes shipments 38, orders 9, inbox 14) don't read the shipments store, so a new shipment never shows on Operations. Onboarding imports don't add parties to Parties (`lib/api/onboarding/index.ts` `confirmMapping` only returns counts). Onboarding connections and Integrations keep separate state.
- **Many entities have no screen at all:** products/price lists, purchase orders to suppliers, commercial invoice and packing list editors, LCs, bookings, containers, expenses or costing, MIS/reports, document templates, shipment import, and any document upload.

---

## 1. Data layer: what is wired

| Domain (`lib/api/<d>/index.ts`) | Reads | Mutations (HTTP endpoint) | Mock behaviour |
|---|---|---|---|
| shipments | list, timeline, calendar, map, get, steps, requirements, messages, tasks, view-pref | `POST /shipments` (create), `PATCH /shipments/{id}/tasks/{task}` {done}, `POST /shipments/{id}/share`, `POST /documents/generate` {type:doc_pack}, `POST /shipments/{id}/check`, `PUT /me/view-preferences/shipments` | In-memory map; new ref from its own counter (`seq: 430`), **not** from Settings numbering (`EXP` next 426, `lib/api/settings/fixtures.ts:120`) |
| documents | list(status), get | `PATCH /documents/{id}/findings/{fid}` {decision}, `POST /documents/{id}/correction-request` | Creates a real approval in the Approvals store |
| approvals | list pending, get | `POST /approvals/{id}/approve` {edits, allow_similar}, `POST /approvals/{id}/reject` {reason} | Real in-memory queue (5 seeded items) |
| operations | summary, shipments(view) | none | Separate fixture, not linked to the shipments store |
| orders | list, get, view-pref | `POST /orders/{id}/quotation-draft`, `/pi-draft`, `/message-draft` {action} | Advances the order stage, adds a draft with a fake approval id |
| parties | list, get, memory, view-pref | `PATCH /parties/{id}` (**only** `document_rules[]` and `preferred_channel`), `POST /memory/{id}/confirm\|reject` | The UI only appends document rules; it never sends `preferred_channel` |
| payments | summary, invoices, reminders, realisation, incentives | `POST /approvals/{id}/approve` (reminder), `POST /payments/reminders/{id}/snooze`, `POST /realisation/{id}/file`, `POST /invoices/{id}/payments`, `POST /payments/exports` {target:tally} | Records reduce the outstanding amount; export only returns a count |
| inbox | threads, thread, linkTargets | `POST /inbox/threads/{id}/link`, `/reply-draft` {instruction}, `/security` {decision:fraud} | Reply draft is templated and kept on the thread only |
| purser | conversations, conversation | `POST /purser/conversations`, `POST …/messages` (SSE), approve actions via `/approvals/{id}/approve` | Canned seeded answers plus `genericAnswer` (`lib/api/purser/fixtures.ts:20,216`) |
| rule-packs | list, get, library, suggestions, samples | `PUT /rule-packs/{id}` (draft rules + publish), `POST /rule-packs` (new or from library), `POST /rule-suggestions/{id}/accept\|reject`, `POST /rule-packs/{id}/preview` | Fully working CRUD on rules |
| automations | overview | `PUT /automations/{key}/policy`, `POST /memory/{id}/confirm\|reject` | Works |
| integrations | list | `POST /integrations/{p}/connect`, `DELETE /integrations/{p}`, `POST …/sync`, `POST …/waitlist` | Works (fake OAuth delay) |
| settings | me, tenant, users, limits, numbering, audit, billing, country packs | `PATCH /tenant`, `POST /users/invite`, `PATCH /users/{id}` {role}, `PUT /approval-limits`, `PUT /numbering-series`, `POST /exports` | Works and writes audit entries |
| onboarding | connections, lane suggestions | multipart `POST /imports` (kind = `parties` or `products` only), `POST /imports/{id}/confirm-mapping`, `POST /integrations/{p}/connect` | CSV is parsed for real; .xlsx gets canned headers; imported rows go nowhere |
| me | nav counts | none | Approvals count is live; shipments, orders and inbox counts are hard-coded |

Auth is a fixed demo user with no token (`lib/auth/session.ts`). The README lists every endpoint the UI calls that backend brief §5 doesn't have (`README.md` "Wiring the backend").

---

## 2. Screen by screen

### 2.1 Operations home `/`
`app/(app)/page.tsx` → `components/operations/operations-screen.tsx`
- **Shows:** greeting; AI line "N tasks done overnight · M decisions need you"; summary cards (next cut-off, document mismatches, money overdue, automations, from `components/operations/summary-cards.tsx`); a table of shipments that need a person, filtered by a view tab.
- **Actions:** links only. "Import from Excel / Tally" goes to `/onboarding?step=import`. "New shipment" goes to `/shipments?new=1`. "Review" goes to `/approvals`. Card links go to the shipment, documents, payments and automations. "+ Filter" and "Display" are plain links to `/shipments` (`components/operations/shipments-table.tsx:33-34`).
- **Persistence:** read-only. Data comes from a separate fixture, so shipments created elsewhere don't appear here.
- **Missing for manual work:** a real filter or sort, a task inbox ("my tasks due today"), a cut-off calendar export, and quick actions.

### 2.2 Shipments list `/shipments`
`components/shipments/shipments-screen.tsx`, `list-view.tsx`, `timeline-view.tsx`, `calendar-view.tsx`, `map-view.tsx`, `new-shipment-dialog.tsx`
- **Shows:** five layouts (List, Board, Timeline/Gantt, Calendar by week, Map); group by stage, risk or customer; built-in views (All, Needs attention, DG, At sea, Mine) and custom saved views; filters for stage, risk, customer, cargo class, port and search; header totals.
- **Actions:**
  - Switch layout, group, show/hide empty groups. Saved to view preferences (mock: localStorage).
  - "Save view" dialog creates a custom saved view (`shipments-screen.tsx:374`). Saved views **can't be renamed or deleted**.
  - "New shipment" (header button, or "+" on any group header) opens the dialog.
  - Calendar: previous, next and current week. Map: select a vessel.
- **Create form "New shipment"** (`new-shipment-dialog.tsx`):
  - Fields: Customer (free text with a datalist of existing customers; not linked to a party id); Cargo (free text); Cargo class (select); Order value (USD only, optional); POL (select, Indian origin ports only); POD (select); Incoterm; Payment terms.
  - Validation: customer and cargo required; value must match `^\d+(\.\d{1,2})?$`.
  - Persists through `useCreateShipment` → `POST /shipments`. The mock builds a full synthetic file: plan, documents, tasks and messages, with ETD fixed at +21 days, HS "Not stated", packages "To be confirmed" (`lib/api/shipments/fixtures.ts:577-608`).
  - **Not captured:** ETD/ETA or dates, consignee/notify/forwarder/CHA, linked order or PO, products or line items, quantity and unit, weights, HS code, currency other than USD, container count or type, carrier, booking number, shipper reference, LC number, or importer flow (import shipments).
- **Board:** no drag-and-drop between stages (README "Known gaps"). No bulk select or bulk actions on any list. No CSV/Excel export.
- **Missing:** edit, cancel, close, archive or duplicate a shipment; manual stage change; shipment import; export; delete saved view.

### 2.3 Shipment file `/shipments/[id]`
`components/shipments/shipment-file.tsx`, `file-plan.tsx`, `file-side.tsx`
- **Shows:** ref and pills; an AI summary banner with one suggested action link; last cross-check banner; route card with phases; Plan card tabs (Timeline steps, Messages, Containers, Tasks); Documents by rule pack (status: verified, awaited, mismatch, todo); Cut-offs with countdowns; pending approvals for this shipment; Details tabs (Cargo, Booking, Parties); an "Ask Purser" box.
- **Actions:**
  - **Share with buyer**: an AI-drafted buyer update, recorded as an approval reference on the shipment only (`lib/api/shipments/index.ts:306-320`).
  - **Generate doc pack**: sets every "Us"-owned todo document to "awaited / Draft ready for approval" and adds an approval reference (`index.ts:322-344`). No document is created, viewable or downloadable.
  - **Run cross-check**: an AI check that stores `last_check` and links to the BL document.
  - **Task checkbox**: done or undone. This is the only in-place edit on the file and it persists (`useSetTaskDone`).
  - Links to Document review, Inbox thread, party, approvals, Purser (preset questions).
- **Read-only blocks:** containers table (number, type, seal, VGM, status; empty state "Container numbers arrive with the booking release from the carrier"), booking, cargo, parties, cut-offs, timeline steps.
- **Missing for manual work:**
  - Can't edit any header or cargo field (HS, weights, packages, value, incoterm, ETD/ETA, vessel).
  - Can't add or edit containers, seal or VGM.
  - Can't enter a booking (number, carrier, vessel, cut-offs).
  - Can't add, assign or delete tasks, or reassign the owner.
  - Can't change stage manually or mark a cut-off done.
  - Can't attach or upload a file, or add a note or comment.
  - Can't create or open a document from the checklist row unless the AI already produced one (`document_id`).
  - No print, download or PDF of any shipment document; no audit trail of the shipment; no cancel.

### 2.4 Documents `/documents`
`components/documents/documents-screen.tsx`
- **Shows:** documents with type, shipment, customer, confidence and review status. Filter: All, Needs review, Correction requested, Checked.
- **Actions:** filter, open a document, link to its shipment. Header "Open inbox". Empty state: "Documents that arrive by email, WhatsApp or upload show up here", but **there is no upload control anywhere** (the only `type="file"` in the app is `components/onboarding/import-step.tsx:159`).
- **Missing:** upload, create from template, download, delete, retag type or shipment, search.

### 2.5 Document review `/documents/[id]` (focus layout)
`components/documents/document-review-screen.tsx`, `finding-card.tsx`, `document-paper.tsx`
- **Shows:** the rendered document page (synthetic paper with highlighted fields, zoom) and AI findings with severity, compared values and confidence.
- **Actions:** for each finding, **Request correction / Accept / Dismiss / Undo** (J/K/A shortcuts). These persist through `PATCH …/findings/{fid}`. Then **Send correction request**, which creates a real approval, or **Mark as checked** when there are no corrections. Links to Approvals and the shipment.
- **Missing:** editing extracted fields (README "Known gaps"), adding a manual finding, re-running the check, downloading the original, replacing the file or uploading a new version, comparing two documents by hand.

### 2.6 Approvals `/approvals`
`components/approvals/approvals-screen.tsx`, `approval-detail.tsx`, `reject-dialog.tsx`
- **Shows:** a queue filtered by All, Deadline risk, Money or Decisions; detail with target, risk flags, payload (message draft, or freight quote options), evidence, and "auto-approved today".
- **Actions:**
  - **Approve** (Cmd+Enter); **Edit** the message subject and body in place (E); pick another quote option; "allow similar" toggle (autonomy, policy-checked in `lib/api/approvals/policy.ts`); **Reject** with a required reason and quick-pick reasons; skip (J/K).
  - All of these persist through approve and reject.
- **Action types:** `send_message | payment_reminder | book_freight | government_filing | bank_detail_change` (`lib/api/approvals/types.ts:6`).
- **Missing:** history of approved and rejected items (only pending is listed; `GET /approvals?status=pending`); reassign or delegate; comments; bulk approve; attachments preview.

### 2.7 Inbox `/inbox`
`components/inbox/inbox-screen.tsx`, `thread-list.tsx`, `thread-detail.tsx`, `link-dialog.tsx`
- **Shows:** threads (email and WhatsApp) with filters All, Email, WhatsApp, Needs action; thread messages; AI summary; extracted facts with confidence; suggested actions; attachments list; security hold (phishing or bank-change) panel.
- **Actions:**
  - **Link** a thread to a shipment or order (searchable dialog; persists).
  - **Draft reply**: the input text is an *instruction*, and the server or mock wraps it into a templated reply (`lib/api/inbox/reply.ts:32`). It is stored as a draft on the thread with "Waiting for approval". You can't type and send a verbatim reply.
  - **Mark as fraud** on held threads (persists).
  - "Call the buyer to verify" dialog (informational only).
  - Suggested "open" actions are links.
- **Missing:** compose a new message, forward, attach a file to a reply, save an attachment into a shipment's documents, archive or mark read/unread, assign a thread, create a shipment or order from a thread, and a "release / verified OK" security decision (only "fraud" exists).

### 2.8 Purser `/purser` (AI chat)
`components/purser/purser-screen.tsx`, `answer.tsx`, `composer.tsx`, `conversation-list.tsx`
- **Shows:** conversation history; streamed answers with steps, tables, sources and action blocks.
- **Actions:** new conversation, ask, Stop, starter prompts. **Approve** the drafted actions in an answer, which resolves approvals (in mock it only changes the block status to "sent"). Links into records.
- **Persistence:** conversations are kept in mock state. Answers are canned (`SEEDED_ANSWERS`) or generic.
- **Missing:** rename or delete conversation. Several screens use Purser as their "create" path (see Orders and Parties).

### 2.9 Orders `/orders`
`components/orders/orders-screen.tsx`, `order-panel.tsx`, `views/*`
- **Shows:** a List or Board grouped by stage (`requirement → quotation_sent → po_received → pi_issued`), with exact sums, channel filter, search and KPIs. The side panel shows the original requirement message or attachment, AI analysis with evidence, a suggested quotation (lines and total) and actions.
- **Actions:**
  - **New quotation** and **Price lists** in the header are links to Purser with a preset prompt (`orders-screen.tsx:161-166`). There is no form.
  - In the panel: **Draft quotation**, **Draft PI**, **Draft message** (follow-up or clarifying question). Each creates an AI draft, advances the order stage and ref in mock (`lib/api/orders/index.ts:111-139`), and toasts "Review" → `/approvals` (the item isn't there in mock).
  - Previous, next, close; layout and group preferences.
- **Missing:**
  - Create an order or enquiry by hand. Edit customer, product, quantity, price or lines.
  - Quotation editor: line items, discount, validity, terms, currency. PI editor.
  - Record that a PO was received (upload a PO); change stage manually; mark lost or cancel; convert order → shipment.
  - Print or PDF of a quotation or PI; revision history.

### 2.10 Parties `/parties`
`components/parties/parties-screen.tsx`, `party-detail.tsx`
- **Shows:** a directory by type (customer, supplier, forwarder, CHA, bank, carrier) with search and counts. Detail shows headline stats, identifiers (country-pack labelled), contacts (name, role, address, channel), preferred channel, hours and languages, document rules, and "learned from your history" facts with evidence and confidence.
- **Actions:**
  - **Add document rule** (free text; appends through `PATCH /parties/{id}`).
  - **Confirm or Forget** learned facts.
  - Ask Purser; link to shipments (goes to the unfiltered `/shipments`).
  - **"Add party" is a link to `/onboarding?step=import`** (`parties-screen.tsx:129`). There is no form.
- **Missing:**
  - Create, edit, delete or merge a party.
  - Add, edit or remove contacts.
  - Edit identifiers (IEC, GST, VAT, EORI).
  - Edit or delete a document rule.
  - Set the preferred channel (the API supports it; the UI doesn't).
  - **Bank details.** The party model has no bank-account fields at all (`lib/api/parties/types.ts`), even though Automations lists "Bank-detail changes" as never automatic.
  - Credit limit, payment terms default, addresses (billing, shipping, notify), documents per party (KYC), per-party statement of account.

### 2.11 Payments `/payments`
`components/payments/payments-screen.tsx`, `summary.tsx`, `invoices-panel.tsx`, `invoice-dialogs.tsx`, `reminders.tsx`, `realisation.tsx`, `incentives.tsx`
- **Shows:** ageing buckets (clickable filter); open receivable invoices as List or Board, grouped, filtered by buyer and terms, with FX to reporting currency; reminder drafts; a realisation tracker (e-BRC steps); incentive claims (RoDTEP-style).
- **Actions:**
  - **Record payment** form (header button, or from the invoice sheet):
    - Fields: Invoice (select), Amount, Date received (≤ today), Bank reference.
    - Validation: invoice required; positive amount; ≤ outstanding; reference required; currency must equal the invoice currency.
    - Persists, reduces the outstanding amount, settles the invoice and adds a realisation row (`lib/api/payments/mock.ts:207`).
  - **Reminders:** Approve & send, Edit body, then Approve; "Wait 3 days" snooze. These persist.
  - **Realisation:** "File" certificate after a confirm checkbox (persists).
  - **Export to Tally:** in mock it only returns a count, so it is cosmetic.
  - Incentive cards link to Approvals.
- **Missing:**
  - Create, edit or cancel an invoice; credit or debit notes.
  - Record a payment not tied to one invoice (advance, on-account, split across invoices).
  - Bank charges or short-payment write-off; FX rate actually realised; choose the receiving bank account.
  - Payables to suppliers or forwarders; expenses; statement of account; download invoice or receipt PDF; manual reminder composition; delete or undo a recorded payment.

### 2.12 Rule packs `/rule-packs` (the most operational screen)
`components/rule-packs/rule-packs-screen.tsx`, `pack-editor.tsx`, `rule-dialog.tsx`, `pack-dialogs.tsx`, `suggestion-card.tsx`, `test-dialog.tsx`
- **Shows:** a list of packs with version and draft status; the pack editor table (condition, document, issuer, lead days, anchor, if-missing); AI-suggested rules; library.
- **Actions:**
  - **New pack** form: Name (required), Country (select), Scope, Description.
  - **Add from library.**
  - **Add, edit or delete a rule.** Dialog: Condition in a deterministic language, validated by the parser in `lib/api/rule-packs/conditions.ts` (inline error); Document (required); Issuer; Lead days (1-3 digits); Anchor (datalist); If missing (segmented).
  - **Publish** a new version.
  - **Test on a shipment**: a deterministic preview with overrides.
  - Accept, Edit first or Reject an AI suggestion.
  - All of these persist.
- **Missing:** rename, archive or delete a pack; version history or rollback; diff between versions.

### 2.13 Automations `/automations`
`components/automations/*`
- **Shows:** automations (Smart inbox, Document reading, Document check, Follow-ups, Freight quotes, Live tracking, Collections, …) with an approval level per automation and per action type; AI suggestions to raise autonomy; a "never automatic" list (money, bank details, first contact, government filing, LC amendment, buyer commitments, deleting data); learned facts.
- **Actions:** set the level (segmented) and per-action select; accept or dismiss a level suggestion; **Pause all / Resume all** (with confirm); Remember or Dismiss learned facts. All of these persist.
- This screen is pure AI governance, with no business records.

### 2.14 Integrations `/integrations`
`components/integrations/*`
- **Shows:** the Tally connector hero, and an app grid (Gmail, Outlook, WhatsApp Business, Excel/CSV import, Container tracking, Google Drive, Bank feeds, ICEGATE status, Slack) with status and "used by".
- **Actions:** Connect or reconnect, Sync now, Settings sheet, Disconnect (with confirm), Join waitlist. All persist in mock.
- **Missing:** field mapping configuration (Tally ledgers), sync logs or errors detail, per-integration settings beyond connect and disconnect.

### 2.15 Settings `/settings`
`components/settings/*`; tabs Company, Team & roles, Approval limits, Numbering, Billing, Audit log, Security & data.
- **Company:**
  - Fields: legal name, trading name, country (drives the country pack), country-pack tax IDs (required or optional per pack), registered address, main ports (UN/LOCODEs), base currency, time zone.
  - Zod validation in `lib/api/settings/validation.ts`; save and reset bar; persists through `PATCH /tenant`.
- **Team & roles:**
  - Invite form: work email, name (optional), role. Inline role change through a select.
  - Roles: owner, admin, ops (Logistics lead), docs (Documentation), finance (Accounts), viewer (`lib/api/settings/types.ts:13-19`).
  - **Missing:** remove or deactivate a user, resend or revoke an invite, custom roles or per-permission matrix, per-user approval limits (limits are per role and category).
- **Approval limits:** an editable grid of limits per role × category (messages, documents, bookings, payments). Validated; persists.
- **Numbering:**
  - Series for Shipment, Quotation, Proforma invoice, Commercial invoice, Packing list, Purchase order. Fields: prefix, year format, separator, digits, next number; validated (`lib/api/settings/numbering.ts`); persists.
  - Note: **nothing consumes it.** Shipment create uses its own counter, and there are no CI, PL or PO screens.
- **Billing:** plan and usage meter, invoice list. The "Email PDF" button is **toast-only** (`components/settings/billing-tab.tsx:66`). No change plan or payment method.
- **Audit log:** filter by actor (all, person, AI, system), paginated "Load more", export request (persists as a request; mock just toasts). The log is read-only, which is fine for an audit log.
- **Security & data:** read-only rows (data region, two-step, SSO, model training); **session timeout** select (persists); data export request (everything, shipments, documents or audit).

### 2.16 Onboarding `/onboarding` (focus layout)
`components/onboarding/*`; steps Company → Connect → Import → Rule packs → Team.
- **Company:** the same company fields; persists to the tenant.
- **Connect:** Gmail, Outlook, WhatsApp and Tally connect buttons. These keep state separate from Integrations.
- **Import:**
  - Drag-and-drop or file picker (.csv, .xlsx, .xls), kind = **parties or products only** (`lib/api/onboarding/types.ts:1`), even though the step subtitle says "Parties, products, shipments".
  - AI-proposed column mapping, which you can edit (per-column select); duplicate detection.
  - Confirm returns counts. In mock **nothing appears in Parties, and there is no products screen**.
  - A Tally connector card.
- **Rule packs (lanes):** pick suggested lanes. Saves `trade_lanes` on the tenant and does **not** create rule packs.
- **Team:** invite rows (email + role, zod-validated), which creates users.

---

## 3. Global gaps: entities with no screen (or no manual path)

| Entity | Status in the UI |
|---|---|
| Products / item master / HS catalogue | **None.** Only importable in onboarding (counts only). Cargo is free text on a shipment. |
| Price lists | **None.** The header button opens a Purser prompt. |
| Quotations (editor, PDF) | **None as an editor.** Only "Draft quotation" (AI) and a read-only suggested-lines table in the Orders panel. |
| Proforma invoice editor | **None.** "Draft PI" (AI) only. |
| Commercial invoice / packing list editor | **None.** Exists only as rule-pack checklist rows and as part of the AI "doc pack". Numbering series exist for both. |
| Purchase orders to suppliers (procurement) | **None.** A numbering series "Purchase order" exists, but there is no screen or entity. Orders are customer-side only. |
| Supplier bills / payables / expenses / freight costs / job costing / margin | **None.** |
| Letters of credit (LC terms, docs, discrepancies, amendments) | **None.** "LC amendments" appears only in the never-automatic list. |
| Bookings (request, confirmation, amendments) | **None.** Read-only booking tab on the shipment; freight quote choice only inside an approval. |
| Containers (stuffing, seal, VGM) | **Read-only** table on the shipment file. |
| Shipping bill / customs (ICEGATE, LEO) filings | Only as approvals or Purser text; no form. |
| Import (inbound) shipments, BoE | **None.** The create form is export-shaped (Indian POL list). |
| Reports / MIS / dashboards (export register, realisation report, GST/duty drawback, sales by buyer) | **None.** Operations cards and the Payments ageing view are the only aggregates. Canvas boards 13 and 14 are absent from `docs/design/canvas.json`. |
| Document templates / letterhead / print layouts | **None.** |
| Document upload / document store / versioning | **None.** Documents only arrive via email or WhatsApp. |
| Users & roles depth (remove user, custom permissions, teams, per-user limits) | **Partial.** Invite and role change only. |
| Numbering settings | **Built (edit)** but not used by any create flow. |
| Audit log | **Built (read, filter, export request).** No per-record history on shipments, orders or parties. |
| Import from Excel | **Partial.** Parties and products only, via onboarding, with mapping. No shipments, orders or invoices; imported rows don't reach screens in mock. |
| Notifications / reminders for people, calendar sync | **None.** |
| Global search across records | Cmd+K searches **page names** and hands the query to Purser (`components/shell/command-palette.tsx:51-54`). A Cmd+F find bar is being added (uncommitted). |
| Bank accounts (own company) and party bank details | **None.** |

---

## 4. Capability matrix

Legend: ✓ = built and persists through a mutation (mock state, plus an HTTP endpoint defined); partial = limited fields or an indirect path; AI = only through an AI draft or suggestion that a person approves; ✗ = absent; mock-only = works in mock but the endpoint isn't in backend brief §5 (TODO(verify)), or it is cosmetic in mock.

| Entity | List | Detail | Create | Edit | Delete/Cancel | Status change | Document output |
|---|---|---|---|---|---|---|---|
| Shipment | ✓ (5 layouts, saved views) | ✓ | partial (8 fields, no dates or parties) | ✗ | ✗ | ✗ (stage is computed) | AI ("Generate doc pack" flips statuses only) |
| Shipment task | ✓ (in file) | ✗ | ✗ (AI or system only) | ✗ | ✗ | ✓ done/undone (mock-only endpoint) | n/a |
| Container | ✓ read-only | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Booking | read-only tab | ✗ | ✗ (AI freight-quote approval) | ✗ | ✗ | ✗ | ✗ |
| Cut-off / plan step | ✓ read-only | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Shipment parties | read-only tab | link to party | ✗ | ✗ | ✗ | n/a | n/a |
| Document (incoming) | ✓ | ✓ review | ✗ (no upload) | ✗ (fields not editable) | ✗ | partial (via findings → checked or correction requested) | ✗ download |
| Document finding | ✓ | ✓ | ✗ | decide only (mock-only endpoint) | dismiss | ✓ | correction request → approval ✓ |
| Approval | ✓ (pending only) | ✓ | ✗ (created by AI flows) | ✓ message body and quote choice | reject ✓ | approve or reject ✓ | n/a |
| Inbox thread | ✓ | ✓ | ✗ | link to shipment or order ✓ | ✗ | fraud only (mock-only) | n/a |
| Outgoing message / reply | via approvals | ✗ | AI (instruction → draft) | in Approvals ✓ | reject | ✗ | n/a |
| Order / enquiry | ✓ (list, board) | ✓ panel | ✗ (Purser link) | ✗ | ✗ | AI (stage advances when a draft is made) | ✗ |
| Quotation | ✗ | suggested lines read-only | AI | ✗ | ✗ | ✗ | ✗ |
| Proforma invoice | ✗ | ✗ | AI | ✗ | ✗ | ✗ | ✗ |
| Commercial invoice / packing list | ✗ | ✗ | AI (doc pack) | ✗ | ✗ | ✗ | ✗ |
| Purchase order (supplier) | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Party | ✓ | ✓ | ✗ (import link) | ✗ (the API allows preferred_channel; the UI doesn't) | ✗ | ✗ | ✗ |
| Party contact / identifiers / bank details | read-only (no bank fields) | — | ✗ | ✗ | ✗ | — | — |
| Party document rule | ✓ | — | ✓ (append) | ✗ | ✗ | — | — |
| Learned fact (memory) | ✓ | — | ✗ (AI) | ✗ | forget ✓ | confirm ✓ | — |
| Receivable invoice | ✓ (ageing, list, board) | ✓ sheet | ✗ | ✗ | ✗ | settles via payment | ✗ |
| Payment receipt | ✗ (no payment history list) | ✗ | ✓ (mock-only endpoint) | ✗ | ✗ | — | ✗ |
| Payment reminder | ✓ | inline | ✗ (AI) | ✓ body | snooze ✓ | approve ✓ | n/a |
| Realisation (e-BRC) | ✓ | inline | ✗ | ✗ | ✗ | "File" ✓ (mock-only) | ✗ |
| Incentive claim | ✓ read-only | ✗ | ✗ | ✗ | ✗ | via approval | ✗ |
| Tally export | — | — | mock-only (count only) | — | — | — | ✗ |
| Rule pack | ✓ | ✓ | ✓ (form, library) | ✗ (name, scope) | ✗ | publish ✓ | n/a |
| Rule | ✓ | ✓ dialog | ✓ | ✓ | ✓ | (draft → published) | n/a |
| Rule suggestion | ✓ | ✓ | ✗ (AI) | edit-then-accept ✓ | reject ✓ | accept ✓ | n/a |
| Automation policy | ✓ | ✓ | ✗ | ✓ level | ✗ | pause or resume ✓ | n/a |
| Integration | ✓ | ✓ sheet | connect ✓ | ✗ | disconnect ✓ | sync ✓ | n/a |
| Company / tenant | — | ✓ | onboarding | ✓ | ✗ | — | n/a |
| User | ✓ | ✗ | invite ✓ | role only ✓ | ✗ | ✗ | n/a |
| Approval limit | ✓ | — | ✗ (fixed grid) | ✓ | ✗ | — | n/a |
| Numbering series | ✓ | — | ✗ (fixed 6) | ✓ | ✗ | — | not consumed |
| Audit entry | ✓ (filter, paging) | ✗ | system | ✗ | ✗ | — | export request ✓ |
| Billing invoice | ✓ | ✗ | ✗ | ✗ | ✗ | — | toast-only "PDF sent" |
| Purser conversation | ✓ | ✓ | ✓ | ✗ | ✗ | — | ✗ |
| Shipment saved view | ✓ | — | ✓ | ✗ | ✗ | — | — |
| Product | ✗ | ✗ | import only (counts) | ✗ | ✗ | ✗ | ✗ |
| LC / expense / booking request / report / template | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

---

## 5. AI-framed vs operational

Rough count of AI markers (`AiMark`, `AiLabel`, `bg-ai`, "Suggested by AI", "AI analysis", "Drafted by AI") and Purser links per component folder:

| Screen | AI markers | Purser links | Character |
|---|---|---|---|
| Shipments (list + file) | 13 | 1 | Mixed. Create and task tick are manual; Share, Doc pack, Cross-check, summary banner and Ask are AI. |
| Rule packs | 9 | 0 | **Mostly operational** (full rule CRUD), plus an AI suggestions rail. |
| Automations | 8 | 0 | Pure AI governance. |
| Purser | 8 | 9 | Pure AI. |
| Orders | 6 | 2 | **Almost entirely AI.** Every action is "Draft …"; "New quotation" and "Price lists" open Purser. |
| Payments | 5 | 0 | Mostly operational (record payment, reminders, filing); reminders are AI drafts. |
| Onboarding | 5 | 0 | Operational setup with AI column mapping and lane suggestions. |
| Inbox | 4 | 0 | AI summary, facts and actions; the reply is AI-drafted from an instruction. |
| Parties | 4 | 1 | Read-mostly. The only edits are appending a rule and confirming AI-learned facts. |
| Approvals | 3 | 0 | The approval queue for AI output (edit, approve, reject). |
| Documents | 1 | 0 | A review of AI findings. |
| Operations | 1 | 0 | Read-only dashboard with an AI line. |
| Settings, Integrations | 0 | 0 | Operational configuration. |

**Conclusion:**
- Of 16 routes, the ones where a person does real record-keeping by hand are **Settings, Rule packs, Integrations, and part of Payments**. Those are configuration and finance-receipt tasks, not the trade workflow.
- The core trade workflow is enquiry → quotation → PO → PI → booking → stuffing → CI/PL/SI → customs → BL → invoice → realisation. Its document and data steps are reachable only as "approve what the AI drafted", or are absent.
- A user who wants to run a shipment without AI can create a shell shipment and tick tasks, and nothing else. They can't enter a booking, containers, dates, parties, line items or documents, and they can't print anything.

---

## 6. Correctness and wiring issues found along the way

1. **Dangling approval ids in mock:**
   - `lib/api/shipments/index.ts:306-344` (share, doc pack), `lib/api/orders/index.ts:85-139` (`apr-ord-NNN`) and `lib/api/inbox/index.ts:77-85` (`apr-reply-…`) never call into `lib/api/approvals/mock-state.ts`.
   - Their "Review" toasts and links lead to "This approval doesn't exist" or to a queue without the item.
   - Only `documents/mock-state.ts` → `createCorrectionRequestMock` is wired.
2. **Operations home and nav counts are static.** `lib/api/operations/fixtures.ts` is independent of the shipments store, and `lib/api/me/index.ts:22` hard-codes three of the four counts.
3. **Shipment numbering ignores Settings.** The mock uses `seq: 430` (`lib/api/shipments/index.ts:93`); Settings says `EXP` next = 426.
4. **Onboarding results aren't used.** Imported parties and products aren't added anywhere; lane picks don't create rule packs; connections aren't shared with Integrations.
5. **Cosmetic actions:** Billing "PDF sent" (toast only); Payments "Export to Tally" (mock returns a count only); Operations "+ Filter" and "Display" (plain links).
6. **Unused API capability:** `PartyPatch.preferred_channel` (`lib/api/parties/types.ts:92`) has no control in the UI.
7. **Many endpoints the UI depends on are not in backend brief §5** (listed in `README.md`, "Wiring the backend" item 3). These include `PATCH /shipments/{id}/tasks/{id}`, `POST /invoices/{id}/payments`, `POST /realisation/{id}/file`, `POST /rule-packs`, `/tenant`, `/users*`, `/numbering-series` and `/approval-limits`. So even the manual writes that exist need backend confirmation.
