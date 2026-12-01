# EximFlow backend: operational capability audit (2026-12-01)

Scope: what a user can actually do through the HTTP API, ignoring how polished the AI layer is. Read-only audit. Nothing was modified, committed or migrated.

- Main: `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-backend` @ `ac66daf` (M1 + validators/packs merged).
- Branches (worktrees under `/Users/kushaldulani/Documents/projects/nt/eximflow/eximflow-wt/`):

| Worktree / branch | Commits ahead | Based on | Behind main | Diff | Uncommitted (at audit time) |
|---|---|---|---|---|---|
| shipments-core `feat/shipments-core` | 4 (+ merge of main) | `ac66daf` | 0 | 49 files, +10.0k | 2 test files modified |
| orders `feat/orders` | 3 (+ merge) | `ac66daf` | 0 | 31 files, +9.2k | `order_support.py`, `sales_order_service.py` modified (~40 lines) |
| rules-checks `feat/rules-checks` | 6 (+ merge) | `ac66daf` | 0 | 48 files, +9.7k | ADRs 0032-0034, `tests/integration/rules/`, API tests, LC service edits (still changing during audit) |
| integrations `feat/integrations` | 3 (+ merge) | `ac66daf` | 0 | 58 files, +7.2k | **all service/integration tests for intake/imports/webhooks are untracked**; `references.py` edits (still changing during audit) |
| approvals `feat/approvals` | 2 | `6399e4a` (pre-validators) | **7** | 56 files, +7.5k | 3 untracked integration test files, 2 modified |
| documents `feat/documents` | 5 | `6399e4a` (pre-validators) | **7** | 64 files, +8.9k | 1 test file modified |

Two branches (approvals, documents) have not merged main's validators/packs. The worktrees for integrations and rules-checks were changing while I read them, so someone is still working in them.

---

## 1. Model / table inventory

Legend: R = repository, S = service, Sc = Pydantic schemas, E = endpoints, T = tests. "Y" = present, "–" = absent.

### 1.1 Main (28 tables, migrations 0001-0004)

| Table | Model file | Fields of note | R | S | Sc | E | T |
|---|---|---|---|---|---|---|---|
| tenants (global) | `app/models/tenant.py` | name, slug, external_org_id (Clerk org), status, home_cell, country, base_currency, timezone, locale, fiscal_year_start_month, trade_roles. **No legal address, tax IDs, IEC/AD code, bank details or logo.** | Y | Y | Y | Y (`/workspace`) | Y |
| users (global), auth_identities | `app/models/user.py` | email, full_name; identity per provider subject | Y | Y | Y | `/me` only | Y |
| memberships | `app/models/membership.py` | role (owner/admin/ops/finance/viewer), status, approval_limit_amount+currency | Y | Y | Y | list/patch | Y |
| numbering_series | `app/models/numbering.py` | key, template (`{seq:N}{fy}{yy}`...), reset (never/calendar/fiscal), next_value, period_label | Y | Y | Y | Y | Y |
| audit_log, domain_events | `app/models/audit.py` | partitioned monthly; actor, action, subject, changes | Y | Y | Y | `/audit`, `/activity` | Y |
| outbox, timers, idempotency_keys | `app/models/outbox.py` | outbox rows, due timers, Idempotency-Key replay | Y | idempotency only | – | – | Y |
| parties | `app/models/party.py` | legal_name, roles[] (customer, supplier, forwarder, CHA, bank, carrier...), country, tax_ids jsonb, email_domains, default_currency, payment_terms_days, credit_limit, preferred_channel, soft delete, version | Y | Y | Y | Y | Y |
| party_addresses | same | kind, lines, city, region, postal, country, is_default (hard delete) | Y | Y | Y | Y | Y |
| contacts | same | name, email, phone/whatsapp (E.164), preferred_channel, is_primary (soft delete) | Y | Y | Y | Y | Y |
| products | `app/models/product.py` | sku (unique live), name, category, hs_code + hs_country, unit (Rec 20), default_packing, net weight, origin, is_dg, attributes jsonb | Y | Y | Y | Y | Y |
| product_dg_info | same | UN number, PSN, IMDG class, subsidiary risks, packing group, marine pollutant, flash point, EmS | Y | Y | Y | GET/PUT | Y |
| currencies, countries, ports (~9.6k), incoterms, units, package_types, container_types, imdg_classes, hs_sections/chapters/headings (global) | `app/models/reference.py` | seeded by `python -m app.seed reference` | Y | Y | Y | read-only | Y |
| ai_runs, llm_calls | `app/models/ai_run.py` | partitioned, RLS | Y | Y | Y | – | Y |

No party bank-account table exists (schema_v0 only has `swift_bic` on parties). Neither does it on any branch.

### 1.2 Branch tables (47 more)

| Branch | Tables | Fields of note | R/S/Sc/E/T |
|---|---|---|---|
| shipments-core (migration 0010) | shipments | ref (numbered EXP-/IMP-), trade_direction, customer/shipper/consignee/notify (FK parties or free text), mode, POL/POD (UN/LOCODE), incoterm + place, payment_method, payment_terms_days, `sales_order_id`/`lc_id` (**bare UUIDs, no FK**), packing_material, is_fcl, stage/previous_stage/hold & cancel reason, owner_user_id, etd/eta, value (derived from lines), risk_level + risk_reasons, open_blocking_discrepancies, payment_overdue | all Y |
| | shipment_lines | product_id FK, sales_order_line_id (bare), HS, qty+unit, packages, net/gross weight, volume, value+currency, origin, marks | all Y |
| | bookings | carrier/forwarder FK, booking number, status (requested→confirmed), vessel/IMO/voyage, etd/eta, **si/vgm/dg/cy/doc cut-offs**, free days, is_current | all Y |
| | containers, container_contents | ISO 6346 number, size_type, seals, tare/cargo/VGM weights, VGM method, reefer temp; contents per shipment line | Y (no delete endpoints) |
| | milestones | code (e.g. customs_cleared, sailed, arrived), planned/actual | Y |
| | tasks | shipment_id, subject, assignee, status, due_at, source (manual/system), dedupe_key | Y |
| | view_preferences, saved_views | user/team page layout (list/board/timeline/calendar/map), group_by, filters, show_empty | Y |
| orders (0011) | requirements, requirement_lines | customer, source_channel/message, delivery window, documents_requested, destination, currency, `analysis` jsonb (AI placeholder); lines: description, grade, specs, qty, unit, target_price | all Y |
| | quotations, quotation_lines | revision chain (supersedes_id), valid_until, full pricing header (freight, insurance rate/cover, discounts, subtotal/goods/total, cost_total, margin), price_source per line | all Y |
| | sales_orders, sales_order_lines | customer PO no/date, **pi_number/pi_date** (the PI is a stamp on the SO, not a separate record), payment_method, advance %, latest ship date, partial/transhipment flags | all Y |
| | purchase_orders, purchase_order_lines | supplier, linked sales_order, order_date, cargo_ready_date, unit cost lines | all Y |
| rules-checks (0014) | rule_packs, rule_pack_versions, doc_requirement_rules, document_dependencies, rule_suggestions | versioned packs, publish workflow, rule conditions jsonb, needed_by_stage, lead_time_days, citations; suggestions with evidence | all Y |
| | check_rules, check_runs, discrepancies | operator-based rules, severity, run inputs + sha256, discrepancy fingerprint per shipment, accept/dismiss | all Y |
| | letters_of_credit, lc_required_documents, lc_conditions, lc_amendments | ~45 parsed MT700 fields, required docs per clause, risky-clause flags, MT707 amendments with accept/reject | all Y |
| documents (0013) | document_types, canonical_fields (global, seeded) | type catalogue (we_generate flag), field registry (normaliser, high-stakes, sensitive) | R/S/Sc/E read-only |
| | documents, document_pages | lineage/version/supersedes, content-addressed storage_key, mime, size, page_count, text layer, render_status; links to shipment/SO/PO as **bare UUIDs** | all Y |
| | document_fields, field_evidence, field_corrections | value_text, normalized, status, confidence, model, reviewed_by; evidence boxes + quote | all Y |
| approvals (0012) | approvals | automation, action_type, subject, channel, recipient, payload, reasoning, confidence, risk flags, scan findings, money amount, route, status, edit_diff, outbox_item_id | all Y |
| | autonomy_policies, feedback | level (always_ask/ask_if_unsure/act_then_tell), earned stats; feedback rows | Y |
| integrations (0015) | integration_connections, webhook_events | provider, Composio account/trigger, health, error counts; webhook dedupe | Y (tests mostly untracked) |
| | message_threads, messages, message_keys, message_attachments | channel, participants, party/shipment/order link (bare UUIDs), summary, risk flags, held; bodies in object storage; attachments with document_id | Y |
| | imports, import_rows | kind parties/products, mapping proposal, per-row result | Y |

**Merge hazard:** every branch migration declares `down_revision = "0004"` (0010, 0011, 0012, 0013, 0014, 0015). Merging all six produces six Alembic heads that must be re-chained or merged. Every branch also edits the same shared files: `app/api/deps.py`, `app/api/v1/router.py`, `app/core/copy.py`, `app/core/exceptions.py`, `app/models/__init__.py`, `app/core/config.py`. Cross-module links (shipment↔sales order, document↔shipment, thread↔shipment, LC↔shipment, check_run↔shipment) are plain UUID columns without foreign keys, which the branch plans say is deliberate ("FKs after those modules merge").

---

## 2. HTTP endpoints (all under `/api/v1`)

### 2.1 Main (50 routes)

| Resource | Routes | C | L | G | U | D/Archive | Workflow / notes |
|---|---|---|---|---|---|---|---|
| Health | `GET /healthz`, `GET /readyz` | | | | | | readiness per dependency |
| Me / workspace | `GET /me`, `GET/PATCH /workspace`, `GET /workspace/members`, `PATCH /workspace/members/{id}` | – | Y | Y | Y | – | member role/status/approval limit. **No invite and no create-workspace endpoint.** `ProvisioningService` is only used by tests, so on main a tenant can be created only by fixtures or SQL. |
| Parties | `GET/POST /parties`, `GET/PATCH/DELETE /parties/{id}` | Y | Y | Y | Y | soft delete | filters role, country, q (trigram), include_inactive; cursor pagination; ETag/If-Match; Idempotency-Key on create. **No group_by/board.** |
| Party addresses | `GET/POST /parties/{id}/addresses`, `PATCH/DELETE …/{address_id}` | Y | Y | – | Y | hard delete | |
| Party contacts | `GET/POST /parties/{id}/contacts`, `PATCH/DELETE …/{contact_id}` | Y | Y | – | Y | soft delete | |
| Products | `GET/POST /products`, `GET/PATCH/DELETE /products/{id}` | Y | Y | Y | Y | soft delete | filters category, is_dg, q; cursor |
| Product DG | `GET/PUT /products/{id}/dangerous-goods` | upsert | | Y | Y | – | |
| Reference | `GET /reference/{countries,currencies,incoterms,units,package-types,container-types,imdg-classes}`, `GET /reference/ports` (+`/{unlocode}`), `GET /reference/hs` | | Y | Y | | | ports: q/country/function + cursor; HS search with level + cursor |
| Audit / activity | `GET /audit`, `GET /activity` | | Y | | | | filter by subject/actor, cursor |
| Numbering | `GET /numbering-series`, `PUT /numbering-series/{key}`, `GET …/{key}/preview` | upsert | Y | preview | Y | – | 9 default series (shipment, import_shipment, rfq, quotation, proforma, sales_order, purchase_order, invoice, packing_list) |

### 2.2 feat/shipments-core (+37 routes)

| Resource | Routes | C | L | G | U | D | Workflow |
|---|---|---|---|---|---|---|---|
| Shipments | `GET /shipments`, `POST /shipments`, `GET/PATCH /shipments/{id}` | Y | Y | Y | Y | – (cancel via transition) | `POST /shipments/{id}/transitions {to, reason}`; list filters stage, risk, customer, cargo, trade_direction, q; **group_by stage/risk/customer + show_empty** (board); cursor |
| Views over shipments | `GET /shipments/timeline?start&end` (Gantt), `GET /shipments/calendar?week`, `GET /shipments/map`, `GET /shipments/{id}/timeline` | | Y | | | | |
| Lines | `GET/POST /shipments/{id}/lines`, `PATCH/DELETE …/lines/{line_id}` | Y | Y | – | Y | Y | |
| Bookings | `GET/POST /shipments/{id}/bookings`, `PATCH …/{booking_id}` | Y | Y | – | Y | – | `POST …/confirm`; `PUT …/cutoffs/{kind}` |
| Containers | `GET/POST /shipments/{id}/containers`, `PATCH …/{container_id}`, `POST …/{container_id}/contents` | Y | Y | – | Y | – | |
| Milestones | `GET/POST /shipments/{id}/milestones` | Y | Y | | | | record actuals, which feed the transition guards |
| Tasks | `GET/POST /shipments/{id}/tasks` (open_only), `PATCH …/{task_id}` | Y | Y | – | Y | – | no cross-shipment "my tasks" list |
| View prefs | `GET/PUT/DELETE /me/view-preferences/{page}`, `GET/PUT /view-preferences/{page}/team` | | | Y | Y | reset | team default for admins |
| Saved views | `GET/POST /saved-views`, `GET/PATCH/DELETE /saved-views/{id}` | Y | Y | Y | Y | Y | |

### 2.3 feat/orders (+25 routes, all under `/orders`)

| Resource | C | L | G | U | D | Workflow |
|---|---|---|---|---|---|---|
| `/orders/requirements` | Y | Y | Y | Y | – | `/transitions`; `/{id}/quotation-draft` (deterministic: prices from this customer's past quotations/SOs, costs from the latest POs) |
| `/orders/quotations` | Y | Y | Y | Y (draft only) | – | `/transitions`, `/revise` (new revision, supersedes), `/accept` (creates a sales order), `/reject` |
| `/orders/sales-orders` | Y | Y | Y | Y | – | `/transitions`, `/proforma` (allocates a PI number, sets status pi_issued; **no document is produced**), `/purchase-orders` (split SO lines into supplier POs) |
| `/orders/purchase-orders` | Y | Y | Y | Y | – | `/transitions` |

All lists take status, customer/supplier, q, **group_by (stage/customer or supplier) + show_empty**, and a cursor. Boards return groups with counts and sums. Writes use ETag/If-Match and creates use Idempotency-Key. Nothing is deleted: records are cancelled through transitions.

### 2.4 feat/rules-checks (+31 routes)

| Resource | Routes | Notes |
|---|---|---|
| Rule packs | `GET/POST /rule-packs`, `POST /rule-packs/install-starter`, `GET/PUT/DELETE(archive) /rule-packs/{id}`, `POST …/publish`, `GET …/versions`, `GET …/versions/{n}` | full CRUD, versioning, publish; filters status, jurisdiction |
| Required documents | `POST /required-documents/preview {facts}` | computes required docs from facts in the body. **Not persisted per shipment** (there is no `shipment_doc_requirements` table) and not wired to shipments |
| Rule suggestions | `GET/POST /rule-suggestions`, `GET …/{id}`, `POST …/accept`, `POST …/reject` | |
| Check rules | `GET /check-rules`, `POST /check-rules/install-starter`, `PATCH /check-rules/{id}` | no create/delete |
| Checks | `POST /checks/run`, `GET /check-runs/{id}` | **the caller supplies the whole field matrix** (`{field_key: {source: value}}`). Checks don't read `document_fields` or shipment/booking data |
| Discrepancies | `GET /discrepancies` (shipment, status, severity, cursor), `GET …/{id}`, `POST …/accept`, `POST …/dismiss` | |
| Letters of credit | `POST /letters-of-credit {mt700 text}`, `GET` list (shipment, status), `GET /{id}`, `GET/POST …/amendments`, `POST …/amendments/{id}/accept|reject` | created only by parsing an MT700; no PATCH or delete |

### 2.5 feat/documents (+11 routes)

`GET /document-types`, `GET /canonical-fields`, `POST /documents` (multipart upload with type, shipment/SO/PO ids, replaces_document_id), `GET /documents` (shipment/SO/PO, type, status, include_superseded, cursor), `GET /documents/{id}`, `GET …/download` (signed URL), `GET …/pages/{n}.png`, `POST …/render`, `GET …/fields`, `PATCH …/fields/{key}` (correct, creating the field if it doesn't exist, so manual entry works), `POST …/fields/{key}/confirm`. There is no document delete or metadata PATCH, and no generate endpoint.

### 2.6 feat/approvals (+8 routes)

`GET /approvals` (status, automation, tab, cursor), `GET /approvals/{id}`, `POST …/approve {edits?, allow_similar?}`, `POST …/reject`, `GET /automations`, `PUT /automations/{key}/policy`, `POST /outbox/{item_id}/undo`, `GET /stream` (SSE with Last-Event-ID). **No endpoint or module calls `ApprovalService.propose`**, so the queue fills only in tests.

### 2.7 feat/integrations (+14 routes)

`GET /integrations`, `POST /integrations/{provider}/connect|sync`, `DELETE /integrations/{provider}`; `GET /inbox/threads` (filter, channel, cursor), `GET /inbox/threads/{id}`, `POST /inbox/threads/{id}/link`, `GET /inbox/messages/{id}/body`; `POST /imports` (xlsx/csv, kind parties|products), `GET /imports`, `GET /imports/{id}`, `POST /imports/{id}/confirm-mapping` (creates parties/products through the main services); `POST /webhooks/composio`, `POST /webhooks/clerk` (Clerk org/user/membership sync, so a tenant can be provisioned from Clerk). There is no reply, reply-draft or send endpoint.

---

## 3. Gap table vs schema_v0.sql and BUILD_PROMPT §1.4/§5

Status scale: **not started** / **model only** / **partial API** / **full CRUD** (CRUD plus the main workflow actions).

| Entity | Status | Where | Notes |
|---|---|---|---|
| Company / tenant settings | partial API | main | name, currency, timezone, locale, FY start, trade roles. No legal address, tax IDs (IEC/GSTIN), bank details or logo, all of which generated documents need. No data export |
| Workspace provisioning | partial | integrations (Clerk webhook) | not possible via API on main |
| Users & roles | partial API | main | list members, change role/status/approval limit. No invite or remove (expected from Clerk). Roles enforced via `app/core/permissions.py` |
| Parties | full CRUD | main | soft delete, search, filters. No group_by. "Learned facts" (memory) not started |
| Contacts / addresses | full CRUD | main | |
| Party bank accounts | **not started** | – | nowhere (schema_v0 only `swift_bic`) |
| Products / DG | full CRUD | main | |
| Supplier products / price lists | **not started** | – | `supplier_products` absent. Quotation drafts only reuse price history |
| Requirements / RFQ | full CRUD | orders | the `analysis` jsonb is empty (RequirementGraph not built). `supplier_rfqs` not started |
| Quotations | full CRUD + workflow | orders | revise/accept/reject, exact arithmetic, Incoterm freight/insurance rules, margin |
| Sales orders | full CRUD + workflow | orders | |
| Proforma invoices | partial | orders | a PI number and date stamped on the SO. No PI document or PDF |
| Purchase orders | full CRUD + workflow | orders | created standalone or split from an SO |
| SO → shipment conversion | **not started** | – | shipment has `sales_order_id` but nothing copies SO lines |
| Shipments | full CRUD + workflow | shipments-core | stage machine, risk, list/board/timeline/calendar/map |
| Bookings | full CRUD (no delete) | shipments-core | confirm, cut-offs |
| Freight quotes | **not started** | – | |
| Containers / packing lines | partial-full | shipments-core | add/update containers and contents, no delete. Packing list = shipment_lines + container_contents |
| Cut-offs | full | shipments-core | 5 kinds on the booking; reminder timers at T-48/24/6 h create tasks |
| Tasks | partial API | shipments-core | per shipment only; no global task list |
| Milestones | partial API | shipments-core | create/list only (manual) |
| Tracking events | **not started** | – | no `tracking_events` table and no provider |
| Documents & files | partial API | documents | upload, versions, signed download, page images, field review. No delete. Extraction not built (fields only via manual PATCH or the internal `write_extracted`) |
| Document generation / templates | **not started** | – | no PDF/HTML rendering, templates or `/documents/generate` anywhere (pdfium is only used to render uploaded PDFs to PNG) |
| Required documents per shipment | partial | rules-checks | preview only; `shipment_doc_requirements` not built |
| Export declarations / shipping bills | **not started** | – | the IN pack lists declaration types as data only |
| Letters of credit | partial API | rules-checks | create-by-MT700, amendments. No edit or delete |
| Check rules / discrepancies | partial API | rules-checks | engine works, but the caller has to assemble the inputs by hand |
| Rule packs | full CRUD + workflow | rules-checks | versions, publish, archive, starter packs, suggestions |
| Approvals | partial API | approvals | the queue and approve/reject/undo work, but nothing produces approvals |
| Autonomy policies / automations | partial API | approvals | list + PUT policy |
| Message threads / messages | partial API | integrations | inbound ingest via Composio webhook, list/read/link. **No outbound send or reply.** The outbox dispatcher (approvals) only has a fake messaging sender |
| Invoices / receivables | **not started** | – | |
| Payments received | **not started** | – | |
| Realisation certificates (e-BRC/FIRA) | **not started** | – | |
| Incentive claims | **not started** | – | IN pack lists the programmes as data only |
| Numbering | full | main | used by shipments (EXP-), orders (QT-, SO/, PO/, PI/) |
| Audit log / activity | full (read) | main | written by every service |
| View preferences / saved views | full CRUD | shipments-core | |
| Imports (Excel/CSV) | partial API | integrations | parties/products with column mapping (heuristic, AI for leftovers) + confirm |
| Integrations (Gmail/WhatsApp) | partial API | integrations | Composio connect/sync/disconnect. Tally, Zoho, carriers and banks not started |
| Operations summary / payments summary | **not started** | – | no `/operations/summary` or `/payments/summary` |
| Purser, memory, skills, evals | **not started** | – | |

Summary: 53-table target plus additions ≈ 65 tables. Main has 28 (11 of them reference data). All branches together add 47, giving 75. The receivables, payments, realisation, incentives, export declarations, tracking, freight quotes, supplier products/RFQs and shipment doc requirements domains are untouched.

---

## 4. Business logic state

- **Shipment state machine** (`eximflow-wt/shipments-core/app/services/shipments/state.py`): pure. planning→booking→docs→customs→at_sea→arrived→payment→closed, plus on_hold (resumes to the stage it left) and cancelled, both requiring a reason. Guards:
  - planning→booking needs ≥1 cargo line.
  - booking→docs and docs→customs need a confirmed booking.
  - customs→at_sea needs the customs_cleared and sailed milestones.
  - at_sea→arrived needs the arrived milestone.
  - arrived→payment and payment→closed have **no guards**.
  - Docs→customs does **not** check required documents. The spec's LEO guard is generic (customs_cleared milestone).

  All writes go through `ShipmentCoordinator` (row lock, If-Match, risk recompute, timer re-plan, audit + domain event). Risk (`risk.py`) comes from cut-off proximity, booking status, open blocking discrepancies and overdue payment. The last two are fields nobody writes yet.
- **Order status machines** (`eximflow-wt/orders/app/services/order_states.py`): explicit transition tables for requirement, quotation, SO and PO, with reasons for lost/cancelled/rejected.
- **Numbering** (`app/core/numbering.py`, `app/services/numbering_service.py`): templated, row-locked, resets by calendar or fiscal year, editable per tenant. Solid.
- **Money**:
  - `app/core/money.py`: Decimal, NUMERIC(18,4), rejects floats, guards currency mismatch.
  - Orders `app/services/pricing.py`: ISO 4217 minor-unit rounding, Incoterm-driven freight/insurance (CIF premium formula), margin.
  - Shipments check that line currencies are consistent.
  - **No FX**: no rate table, conversion, or stored rate/date.
- **Country packs** (`app/packs/`): 19 packs (`_global`, ae, bd, ca, cn, eg, eu, id, in_, jp, ke, kr, ma, mx, ng, th, us, vn, za) as immutable data: tax-ID types with validators (GSTIN/IEC/PAN, EU VAT...), tariff digit schedules, declaration types, incentive programmes, FY start, default currency. 10 `TODO(verify)` notes. **No service on main uses them.** Party `tax_ids` is free-form `{type, value}` and isn't validated against packs. Branch use is light: integrations import dedupe/values and rules-checks EU region membership.
- **Validators** (`app/validators/`): arithmetic, banking (IBAN/BIC), checksums, contact (E.164/email), container (ISO 6346), dates, DG, HS, Incoterms, ISO codes, UN/LOCODE, units. The Result model is well tested (3,096 parametrised cases). Shipments and orders reuse them. Party and product writes on main only use schema regexes.
- **Document generation**: none. No templates and no PDF writer (no weasyprint/reportlab/jinja). pypdfium2 is used only to rasterise uploaded PDFs (documents branch).
- **File storage**: `app/clients/storage/{s3,fake}.py` on main (S3/RustFS). Only the documents branch uses it, for content-addressed uploads, signed URLs and page images. The integrations branch stores message bodies and attachments. Virus scanning port is noop or fake.
- **Background jobs**:
  - main: Celery app with only a `ping` task and an empty beat schedule.
  - shipments-core: `timers.scan` beat every 30 s → `timers.fire_due` → cut-off reminder tasks.
  - approvals: outbox scan/dispatch and approval expiry scan.
  - documents: render task.
  - integrations: ingest worker.

  Each branch edits `app/workers/tasks.py` and the beat schedule independently, so these will conflict on merge.
- **External adapters**: Composio has a real SDK client. Messaging sender, rendering and LLM all have fakes, and messaging has **only** a fake. OIDC/Clerk is real.

---

## 5. Quality notes

- **Main test collection**: 5,100 tests collected (`uv run pytest -q --co`, 213 s).
  - validators: 3,096 (parametrised)
  - packs: 1,294
  - ai: 154
  - core: 92
  - clients: 85
  - seed: 78
  - integration: ~205 (parties 46, workspace 22, auth 17, products 18, reference 50, RLS 14, ai_runs 16, reliability 9...)
  - api: 35
  - schemas: 30
  - services: 16
  - db: 13
  - workers: 3

  Integration tests use testcontainers and need Docker. I didn't run them. M1 record says 710 passed at the wave-0 gate.
- **Branch tests** (static `def test_` counts in new files; parametrisation makes the real numbers higher):

| Branch | New test functions | Areas |
|---|---|---|
| shipments-core | ~155 | state 19, risk 13, reminders 7, schemas 19, API 23, sub-resources 20, views 13, coordinator 9, flow 9, cut-off reminders 8, RLS 3, timers 5 |
| orders | ~110 | pricing 33, API integration 41, support 10, states 6, RLS 5 |
| rules-checks | ~150 | check engine 49, requirements 26, MT700 21, golden 6, normalise 8, API integration ~30 (mostly uncommitted) |
| documents | ~165 | API 34, fields 21, rendering 28, DB 13, normalisers/evidence/status 25 |
| approvals | ~190 | service 44, dispatcher 24, autonomy 29, scanner 19, API 19 (untracked), stream 17 |
| integrations | ~105, **all untracked** | screening 21, normalise 17, mapping 20, dedupe 17, webhook signing 11. No committed API/integration tests for inbox, imports or webhooks |

- Stubs and fakes:
  - The messaging sender is fake-only (`eximflow-wt/approvals/app/clients/messaging/factory.py`, with a TODO(verify)).
  - The virus scanner is noop or fake.
  - The approvals queue has no producers.
  - Requirement `analysis` and document extraction are empty placeholders for later AI workflows.
  - Composio falls back to a fake when no key is set.
  - The documents plan lists open items: OCR, re-queue sweep, calibration, FKs.
- No real TODO/FIXME debt in code apart from the 10 `TODO(verify)` notes in packs and messaging.
- Integration risks:
  - 6 Alembic heads.
  - Shared-file conflicts.
  - approvals and documents are 7 commits behind main.
  - Bare-UUID cross-links need FKs and joined reads after the merge. For example, `ShipmentDetail` can't show documents, messages or LC.

---

## 6. Verdict

Reference exporter workflow (17 steps):

1. onboard company + users
2. master data
3. RFQ
4. quotation
5. SO/PI
6. supplier PO
7. plan shipment
8. book, cut-offs, containers
9. generate own docs (PI/CI/PL/SI/VGM)
10. receive/review third-party docs
11. cross-check docs / LC
12. export declaration
13. send messages to parties with approval
14. track sailing/arrival
15. invoice / receivable / payment
16. realisation + incentives
17. close

**Main only: about 10%.** Steps 2 (parties, contacts, addresses, products, DG) and part of step 1 (workspace settings and roles, but no way to create a workspace through the API) work, plus reference data, numbering and audit. A user can't create a shipment, order or document on main. It is a well-built foundation and master-data service, not yet an operational product.

**All branches merged: about 40-45% of steps, realistically about 35%** once you count the missing glue.
- Full: steps 2-8 and 17. That covers RFQ→quote→SO→PO with exact pricing, and shipments with stages, guards, bookings, cut-off reminders, containers, tasks and boards.
- Partial:
  - step 1, through Clerk sync;
  - step 10: upload, page images and manual field review, without extraction;
  - step 11: the check engine and MT700 parser, but the caller hand-feeds the inputs;
  - step 13: inbound inbox only; outbound has no real sender and approvals have no producers;
  - step 14: manual milestones only.
- Absent: steps 9 (no document generation at all, and the PI is just a number), 12, 15 and 16, plus SO→shipment conversion, persisted required documents per shipment, FX, party bank accounts and the operations/payments summaries.
- Merging itself needs work first: re-chaining 6 migration heads, resolving shared-file conflicts, and adding FKs and joined reads across modules.

The finance half of the lifecycle (invoices, receivables, payments, realisation, incentives) and producing any document a customer or bank would receive are the biggest operational gaps. Neither depends on the AI layer.
