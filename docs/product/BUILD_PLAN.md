# EximFlow build plan: everything in the Build Map

*Re-baselined 6 Dec 2026 against `dev` (first written 2 Dec 2026). Covers all 215 capabilities in the Build Map (https://claude.ai/artifact/E7P6UgMddfR7zXXDF96NEJ): core v1, P1, P2, the AI layer and running EximFlow as a business, across the backend, frontend, landing site and operations. Every capability is assigned to a wave and to the epic that owns it in the appendix ([Waves → epics](#waves--epics)). Read with [SCOPE_OF_WORK.md](SCOPE_OF_WORK.md), [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md), [API_PLAN.md](API_PLAN.md), [CORE_PRODUCT_CHECKLIST.md](CORE_PRODUCT_CHECKLIST.md), [GLOBAL_PLAN.md](GLOBAL_PLAN.md) and [AI-agentic.md](../plans/AI-agentic.md).*

**Direction (owner, 2 Dec 2026).** Customers in every country from day one: India is one country pack among many, and the global work runs as waves G1–G5 ([GLOBAL_PLAN.md](GLOBAL_PLAN.md)). Every agentic AI feature is built from day one, in parallel with the core, as waves AG1–AG6 ([ADR 0210](../adr/0210-agentic-architecture.md), [AI-agentic.md](../plans/AI-agentic.md)). Every AI job keeps its manual twin and its switch (CLAUDE.md rule 12). The owner's decisions are recorded once, in [DECISIONS.md](DECISIONS.md) and [ADR 0250](../adr/0250-owner-decisions-2026-12.md); this plan links them instead of restating them. Work is dispatched as GitHub epics E01–E14 (backend issues #2–#15).

---

## 1. What "done" means

A capability is done when all five parts exist (Build Map §00):

| Part | What | Where |
|---|---|---|
| 1. Backend | Tables, rules, endpoints, tenant isolation, tests at every layer | `eximflow-backend` |
| 2. Screen | List, form, detail and history on the real API, real sign-in, data survives a reload | `eximflow-frontend` |
| 3. Pack data | Formats, deadlines, rates and documents per country, with effective dates (jurisdiction-specific rows only) | `app/packs/<iso2>/` |
| 4. AI twin | Optional: an AI job that fills the same form; the manual path works with AI off | `app/ai/`, behind its switch |
| 5. Proof | An end-to-end test of the user's real task with AI off | backend e2e, then Playwright in the frontend |

## 2. Where we are (6 Dec 2026)

Measured on `dev` (backend head `0585`, frontend `dev` e7d607f). Each number has the command that produced it.

| Measure | Value | Command |
|---|---|---|
| OpenAPI paths / operations | 615 / 870 | `make openapi`, then `python3 -c "import json;s=json.load(open('openapi.json'))['paths'];print(len(s),sum(1 for p in s.values() for m in p if m in('get','post','put','patch','delete')))"` |
| Collected backend tests | 23,582 | `uv run pytest --collect-only -q -p no:cacheprovider \| tail -1` |
| Migration head | `0585` | `uv run alembic heads` |
| Frontend routes | 183 | `find app -name page.tsx \| wc -l` (in `eximflow-frontend`) |
| Frontend screens built | 306 of 308 inventory screens (counted 3 Dec; not re-measured) | [SCREEN_INVENTORY.md](SCREEN_INVENTORY.md) against the routes |
| Mock endpoints still in the frontend | 279 distinct `// MOCK:` markers | `grep -rhoE "MOCK: (GET\|POST\|PUT\|PATCH\|DELETE) [^ ]+" lib components \| sort -u \| wc -l` |

Capabilities by status (counted from the appendix; a row counts as built when its routes exist on `dev`, and rows whose status could not be decided quickly from code are `unverified`):

| Tier | Capabilities | Built on dev | Partly built | Planned or blocked | Not built or unverified |
|---|---|---|---|---|---|
| Core v1 | 104 | 98 | 4 | 0 | 2 |
| P1 | 62 | 41 | 2 | 8 | 11 |
| P2 | 18 | 10 | 1 | 4 | 3 |
| AI | 20 | 18 | 0 | 2 | 0 |
| Business | 11 | 0 | 3 | 2 | 6 |
| **Total** | **215** | **167** | **10** | **16** | **22** |

- **Backend:** Builds 1–3 are merged and the P1 and P2 backend waves are largely built (see the appendix). Epics E01–E14 now own the remainder; the open tickets are linked from each epic. The 13-step AI-off acceptance test passes over the API.
- **Frontend:** a Next.js 16 app with 183 routes; the screens exist and run on mock data by default. Switching them to the real API is E02 (#3); real sign-in and production configuration are E03 (#4); quality, languages and accessibility are E14 (#15). The critical path is now the switch from mocks to the real API.
- **Landing:** built; self-hosted deployment exists; prices and legal text remain placeholders for the owner.
- **Operations:** runbooks, backups and restore drill exist. Cloud and hosting are parked by the owner (ADR 0250 §7).

## 3. Workstreams

| Stream | Repo | Runs | Lead |
|---|---|---|---|
| Backend | `eximflow-backend` | epics E02–E13 ([Waves → epics](#waves--epics)); ticket by ticket | orchestrator session + ticket agents |
| Frontend | `eximflow-frontend` | waves F0 → F7, then F-P1, F-P2 (one wave behind the backend), tracked in E02, E03 and E14 | orchestrator session + ticket agents |
| Landing and help | `eximflow-landing` | deploy, pricing, pack coverage page, help centre | agents + owner accounts |
| Mobile app | `eximflow-app` (Expo) | after F7: approvals, inbox, voice notes for owners | P2 |
| Operations | `deploy/`, runbooks | staging, production cell, monitoring, status page | owner approval needed |
| Business | — | onboarding service, partners, security programme (the billing and screening code is in G4 and G1) | owner + agents for the code parts |

The backend and frontend run **in parallel**: the frontend builds each phase's screens as soon as that phase's API exists. Work is dispatched as tickets under the epics (§8), a few at a time on one machine.

## 4. Order of work

| Stage | Backend | Frontend | Other | Exit |
|---|---|---|---|---|
| 1. Core v1 complete (done on dev) | B3A and B3B merged; AG1 and G1 started alongside | F0 foundation, F1 (C0–C1) | Owner decisions in §9 | 13-step AI-off acceptance test passes over the API |
| 2. Core v1 usable | P1-W1, G1, AG1 | F2–F6 (C2–C7) | Staging (ADR 0069; parked, ADR 0250 §7); landing deployed | The same 13 steps pass **through the UI** (Playwright) on staging |
| 3. Design partners | P1-W2, G2, AG2–AG3 | F7 (AI screens), F-P1 for W1 | 3–5 design partners in more than one country (needs G1–G2); AI in shadow mode | Partners run real trades by hand; AI accuracy measured |
| 4. Wider market | P1-W3, G3–G5, AG4–AG5 | F-P1 for W2–W3, Arabic and Spanish UI | Billing live (E13; provider chosen by the owner); help centre; status page. Cloud and hosting parked by the owner (ADR 0250 §7) | P1 screens live; Deep packs signed off by experts; AI jobs switched on where shadow accuracy passes |
| 5. Differentiators | P2-W1, P2-W2, AG6 | F-P2, mobile app | Partner programme; SOC 2 / ISO 27001 path | P2 shipped |

## 5. Backend waves

Waves are the design groupings of the Build Map rows; each is now delivered as tickets under an epic (§8). Numbers in brackets are Build Map rows (appendix).

<a id="waves--epics"></a>
### Waves → epics

| Wave | Scope | Epic that owns it | State on `dev` |
|---|---|---|---|
| B3A | Reports, open-balance imports, Tally bridge | E02 (#3) for the screens | done (merged) |
| B3B | Acceptance test, setup, money and document gaps, packs close-out | E02 (#3); E03 (#4) for sign-up screening and 2FA | done (merged) |
| P1-W1 | Platform access, masters, product quality, buy and stock, sell extras | E02 (#3) for screens; gaps (rows 51, 63, 68) have no ticket yet | mostly built |
| P1-W2 | Shipping, documents, compliance | E08 (#9); origin worksheets and screening E06 (#7) | mostly built; E08 extends |
| P1-W3 | Money, risk, collaboration, insight, accounting | E09 (#10) money and risk; E10 (#11) collaboration, insight, accounting | partly built |
| P2-W1, P2-W2 | Finance, partners, portals, sourcing; integrations, designer, languages | E11 (#12); UI languages E14 (#15) | partly built |
| AG1–AG6 | Agentic AI | E05 (#6) | AG1 built; desks and channels open |
| G1–G3 | Pack framework, invoice tax, calendars, import side, export controls, destination requirements | E06 (#7) | G1 screening and framework built; rest open |
| G2–G3 packs, G4 packs | Deep, Standard and Basic country packs | E07 (#8; Asia-Pacific child epic #298) | in progress |
| G4 billing | Global billing | E13 (#14) | planned |
| G5 | Launch cells (parked), Arabic and Spanish copy, Basic packs, sign-off | E07 (#8) packs; E14 (#15) languages; cells parked (ADR 0250 §7) | partly |
| F0–F7, F-P1, F-P2 | Frontend waves | E02 (#3) real API; E03 (#4) sign-in; E14 (#15) quality | screens built; on mock by default |
| BIZ | Business and operations track | E01 (#2) tracks; E12 (#13) production adapters and security; owner | owner-driven |
| Seed and write-path tests | Demo data, end-to-end write tests | E04 (#5) | in progress |

Epic issues: E01 #2, E02 #3, E03 #4, E04 #5, E05 #6, E06 #7, E07 #8, E08 #9, E09 #10, E10 #11, E11 #12, E12 #13, E13 #14, E14 #15.

### B3A — Core v1, phase C7 (done on dev)
| Agent | Scope |
|---|---|
| reports | Report catalogue, the seven P0 reports, XLSX/CSV/PDF export, saved report views (Report catalogue with export) |
| import-balances | Open-balance import kinds: price lists, open orders, shipments, invoices, realisations, LCs (Excel import wizard) |
| tally-bridge | Tally sync endpoints, scoped bridge keys, jobs, sync log; `connectors/tally-bridge` (Tally sync) |

### B3B — Core v1 close-out (done on dev)
| Agent | Scope |
|---|---|
| acceptance | The 13-step AI-off acceptance test (CHECKLIST §6) over the API as one test; fixes or reports every gap it finds |
| setup-gaps | Party tax IDs validated by each party's country pack; onboarding progress API; 2FA/SSO policy (workspace "require 2FA", enforced from Clerk session claims); customer screening at sign-up (sanctioned jurisdictions as data) |
| money-gaps | Advances against orders applied to later invoices; supplier advances (`/outgoing-payments`); realised FX gain or loss; owner dashboard API (order book, cash, overdue, risk, alerts) |
| documents-gaps | Missing core documents (beneficiary certificate, shipment advice); consistency view `GET /shipments/{id}/consistency` |
| packs-close-out | Refund and incentive tracker data beyond India (US drawback, China VAT rebate); one `docs/reference/VERIFY.md` listing every `TODO(verify)` for the owner |

"Phone-friendly web" (v1) is frontend work, owned by E14 (#15).

### P1-W1 — Platform, masters, buying and selling
| Agent | Scope |
|---|---|
| platform-access | Custom roles and field-level hiding (cost, margin, supplier); public API keys and outbound webhooks for customers (data residency moved to G1 notes and G5 cells) |
| masters-ext | Branches, plants and warehouses; multi-entity groups across countries; merge duplicate parties; KYC files with expiry; credit limits and exposure (checked at order confirmation) |
| product-quality | Specifications for CoA; product certificates and SDS with expiry; approved suppliers per product; quality checks and CoA generated from the spec |
| buy-stock | Goods receipt; lots and batches with expiry and allocation; supplier bills with PO/receipt matching; import purchase orders |
| sell-extras | Buyer PO compared with the quote; sample requests and dispatch; LC terms sheet before the LC is opened; refund rates as dated pack data in costing |

The import side (import shipments, declarations with duty and tax, landed cost) moved to G1 `import-core`.

### P1-W2 — Shipping, documents and compliance
| Agent | Scope |
|---|---|
| ship-ext | DG declaration from product data; cargo insurance declaration; demurrage and detention free time; inland trips; split, merge and clone; container load plan |
| docs-ext | Document sets and courier dispatch; per-buyer template variants; labels and shipping marks; digital signature (signing port + fake; provider decision) |
| origin-legal | Certificates of origin including preferential; FTA origin worksheets; legalisation and attestation tracking |
| incentives-ext | Duty-relief licence ledgers (AA/EPCG, IMMEX, inward processing); e-scrips; compliance calendar; extension and write-off requests |

`screening-controls` is split across the global waves: screening in G1, export controls in G2, destination requirement packs in G3. Documents in the buyer's language moved to G4 `doc-languages`.

### P1-W3 — Money, risk, collaboration, insight and accounting
| Agent | Scope |
|---|---|
| costs-margin | Vendor bills and shipment costs; profit per order and shipment; forward contracts |
| bank-and-gov-data | Bank statement import and matching (MT940, CAMT.053, CSV rules); government data files (e-invoice, e-way bill, e-BRC bulk) |
| risk-claims | Claims (quality, quantity, transit); cargo insurance claims; credit insurance |
| collaboration | Calls and meetings log; playbooks; share links (scoped, expiring, no account) |
| insight-2 | LC, sales, margin, freight and licence reports; scheduled reports by email |
| accounting-sync | Zoho Books, Xero and QuickBooks on the Tally sync-job model (sanctions list feeds moved to G1 `screening`) |

### P2-W1 — Finance, partners, portals and sourcing
| Agent | Scope |
|---|---|
| trade-finance | Transferable and back-to-back LCs; guarantees and standby LCs; trade finance facilities |
| partners | Agents and commission agreements; commissions payable; returns and re-imports; buyer and supplier tickets |
| portals | Portals for buyers, suppliers, brokers and forwarders (external users with record-level access) |
| sourcing | Supplier RFQs and quote comparison; job work and subcontracting; leads from marketplaces and the website |

### P2-W2 — Integrations, designer and languages
| Agent | Scope |
|---|---|
| integrations-2 | Live carrier tracking (switch on Terminal49 + DCSA); bank feeds; e-signature provider; Google Drive and OneDrive |
| designer | Self-serve template designer |
| i18n | UI languages after Arabic and Spanish (G5 `i18n-ui` builds the copy catalogue, user locale and RTL flag): Portuguese, Simplified Chinese, French |

### AI waves (AG1–AG6)

The owner's direction of 2 Dec 2026 is to build every agentic feature from day one, in parallel with the core. The AI waves are therefore AG1–AG6 in [docs/plans/AI-agentic.md](../plans/AI-agentic.md), which implements [ADR 0210](../adr/0210-agentic-architecture.md) (proposed; open owner items are listed in [DECISIONS.md](DECISIONS.md)). They replace AI-1..AI-3. Owner: E05 (#6).

| Wave | Scope | Depends on |
|---|---|---|
| AG1 | Desk runtime and AI gateway; shadow mode and accuracy dashboard; autonomy gates, provenance and demotion; AI usage meters; router extensions (batch, transcribe, regions); eval harness v2 | `main` |
| AG2 | Documentation, Logistics, Collections and Sales desks; "Draft with AI" (`POST /ai/drafts`) for every editor; questions answered as reports | AG1, B3A reports |
| AG3 | Owner channel on WhatsApp with approval buttons and step-up; voice notes and calls into records; multilingual drafts | AG1 |
| AG4 | MCP server for customers' AI clients; partner MCP client; A2A channel; carrier booking APIs; external red team | AG1 |
| AG5 | AI twins for P1 modules (quality documents, customs and LC, buy side, compliance assist, money, claims) | P1-W1..W3, AG1 |
| AG6 | Regulatory watch with pack change proposals; published accuracy; P2 twins | AG1, P2 waves |

### Global waves (G1–G5)

Per-agent scope, migrations and acceptance tests are in [GLOBAL_PLAN.md §6](GLOBAL_PLAN.md). Tiering on day one: Deep packs IN, EU, US, GB, AE, SG; 21 Standard packs; a Basic pack for every other country.

| Wave | Scope | Depends on |
|---|---|---|
| G1 | Pack framework v2; invoice tax treatment and e-invoice references; business-day calendars and port time zones; retention and residency notes; sanctions and denied-party screening (built on dev); the import side (import shipments, declarations with duty and tax, landed cost) | B3B packs work (setup-gaps, packs-close-out) |
| G2 | Deep packs EU, US, GB, AE and SG; export controls | G1 |
| G3 | India complete; destination requirement packs; Standard packs CN/HK, JP/KR/AU, the Americas, CH/TR | G1 |
| G4 | Proceeds rules beyond India; GCC and Africa, South Asia and ASEAN packs; documents in the buyer's language; global billing | G1 |
| G5 | Launch cells (parked by the owner, ADR 0250 §7); Arabic and Spanish UI copy; Basic packs for every other country; verification sign-off; six global AI-off acceptance scenarios | G2–G4 |

Owner: E06 (#7) for G1; E07 (#8) for G2–G4 packs; E13 (#14) for global billing. G1 replaces P1-W1 `import-side` and the residency part of `platform-access`; G2–G3 replace P1-W2 `screening-controls`. **Expert review is the critical path:** a customs broker and an indirect-tax adviser per Deep pack, booked during G2.

## 6. Frontend waves (`eximflow-frontend`)

Each wave replaces mock data with the real API (types generated from `openapi.json`), real sign-in (Clerk) and the shared patterns (inventory section W). One agent per screen group.

| Wave | Screen groups (SCREEN_INVENTORY) | Exit |
|---|---|---|
| F0 | Foundation: Clerk sign-in, generated API client, problem+json errors, SSE live updates; app shell and navigation (SCOPE §6); shared patterns W (lists with views and boards, forms, detail, history, files, comments, tasks, export, search and lookup, notifications); phone layouts; A (access and shell) | A user signs in and sees real, live data in the shell |
| F1 | B onboarding, D parties, E products and pricing, F sales, G purchasing, Q settings (company, users, roles, numbering) | C0 and C1 exit checks through the UI |
| F2 | H shipments, C home and work (operations home, my tasks) | C2 exit check through the UI |
| F3 | I documents and templates, N messages and inbox, U print layout review | C3 exit check through the UI |
| F4 | J customs, K letters of credit and bank | C4 exit check through the UI |
| F5 | L money, M realisation and incentives | C5 and C6 exit checks through the UI |
| F6 | O reports, P data in and out (incl. Tally settings), remaining Q settings | The 13-step acceptance test through the UI (Playwright) |
| F7 | T AI layer screens (Purser, approvals, automations, AI switches, memory) | Every AI screen works and hides when its switch is off |
| F-P1, F-P2 | Screens for each backend P1/P2 wave, one wave behind it | Each wave's acceptance flow through the UI |

## 7. Business and operations track

| Capability | What gets built | Who |
|---|---|---|
| Landing site and pricing page | Real prices, legal review, real screenshots (after F2); self-hosted deployment exists | Agents + owner accounts |
| Billing and subscriptions | Plans, trials, seats, invoices, tax on digital services; `GET /billing` | E13 (#14), provider-agnostic; provider chosen by the owner with the CA |
| Customer screening at sign-up | Refuse workspaces in comprehensively sanctioned jurisdictions | E03 (#4) |
| Onboarding and migration service | Process and playbook on top of the import wizard and templates | Owner + agents for tooling |
| Help centre, guides and support desk | Docs site (landing repo); support desk tool | Agents + tool decision |
| Regulatory watch | Process and source list per pack; AI proposing pack updates for approval | Owner + E05 (AG6) |
| Pack coverage page | Public page from `GET /country-packs` showing tier and depth per country | Data in E07 (G5 `basic-coverage`); page by an agent in the landing repo |
| Security and privacy programme | DPA, sub-processor list, ASVS L2 evidence now; SOC 2 / ISO 27001 later | Agents draft, owner signs |
| Monitoring, backups and status page | Staging and production per ADR 0069 (cloud and hosting parked, ADR 0250 §7); public status page | Owner approval + agents; E12 (#13) for adapters |
| Partner programme | Brokers, forwarders and trade councils as channels | Owner |
| Product analytics and feedback loop | Event tracking on key flows; feedback capture | Agent, after the tool decision |

## 8. How work runs now

Work is dispatched as tickets under epics E01–E14 (backend issues #2–#15), not as waves. The workflow is in [TICKET_STANDARD.md](../agents/TICKET_STANDARD.md).

- **Ticket workflow:** one ticket, one worktree and branch (`t/<number>-<slug>`) from `dev`; a pull request with review; merge to `dev`, then `stage`, then `main` (production). Branches are kept after merge. Agents read `docs/AGENT_BRIEF.md`, `CLAUDE.md`, the ADRs, this plan and their API_PLAN sections. The orchestrator merges; agents do not push or merge.
- Each ticket owns named files and has acceptance criteria that map to tests; shared files change additively.
- Migrations that change shared CHECK lists extend the live constraint and downgrade only their own values. Each ticket re-chains its migration onto the current head.
- Every route carries `x-screens` and is mapped in API_PLAN (`make api-coverage-check` in CI).
- **Reserved numbers per epic** (the older per-wave table is retired; numbers already used by waves B3A to G5 stay in the ADR index):

| Epic | Migrations | ADRs |
|---|---|---|
| E01 docs (#2) | none | 0250–0254 |
| E02 real API (#3) | 0300–0309 | 0255–0259 |
| E03 sign-in and production config (#4) | 0310–0319 | 0260–0264 |
| E05 agentic AI (#6) | 0122 and 0320–0349 | 0213 and 0265–0279 |
| E06 global framework (#7) | 0350–0379 | 0280–0299 |
| E07 Deep country packs (#8) | 0380–0429 | 0300–0349 |
| E08 shipments and documents (#9) | 0430–0459 | 0350–0369 |
| E09 money, incentives, risk (#10) | 0460–0489 | 0370–0389 |
| E10 collaboration, insight, accounting (#11) | 0490–0519 | 0390–0409 |
| E11 P2 (#12) | 0520–0559 | 0410–0429 |
| E12 production adapters and security (#13) | 0560–0569 | 0430–0434 |
| E13 billing (#14) | 0570–0579 | 0435–0439 |

E04 (#5) and E14 (#15) reserve no numbers.

## 9. Decisions only the owner can make

The decisions already taken are in [DECISIONS.md](DECISIONS.md) and [ADR 0250](../adr/0250-owner-decisions-2026-12.md). The table lists only what is still open.

| Decision | Needed before | Recommendation |
|---|---|---|
| Cloud, staging and production hosting (ADR 0069) | When the owner unparks it | Parked by the owner (ADR 0250 §7); no launch-cell recommendation until then |
| Billing provider | Billing (E13, #14) | Provider-agnostic billing; the owner chooses the provider with the CA (ADR 0250) |
| Paid services to switch on: Composio, LLM keys (two model families for evals), Terminal49, sanctions data, e-signature, speech-to-text, support desk, status page, product analytics, Langfuse hosting (ADR 0070) | As each wave needs it | Switch on Composio and LLM keys for design partners; the rest per wave |
| Design partners (3–5 real exporters) | Stage 3 | Needed for real AI accuracy numbers (shadow mode) |
| Agentic AI direction (Build Map §18, ten questions) | AG1 | Answered in ADR 0210 (proposed); open owner items are in [DECISIONS.md](DECISIONS.md), ADR 0210 §14 and AI-agentic.md §10 |
| Regulatory facts marked `TODO(verify)` (IN customs formats, e-BRC file, RBI realisation periods, AD code, RoDTEP cap, ITC-HS licence) | Before C4–C6 go live with customers | One review with a customs broker and a banker, using `docs/reference/VERIFY.md` |
| Global decisions: tiering, e-invoicing scope, who we refuse at sign-up, screening data, China, UI languages | G1–G2 | GLOBAL_PLAN §8 decisions 1, 3, 5, 6, 7 and 9 |
| Windows code-signing certificate and a Tally Prime test instance | Tally pilot | Buy the certificate when the first Tally customer signs |

## 10. Risks

| Risk | Mitigation |
|---|---|
| Frontend screens run on mock data; switching 279 mock endpoints to the real API is the critical path | E02 (#3) switches screens in order; E03 (#4) blocks mocks in production builds |
| Pack data wrong or stale | `VERIFY.md` review; regulatory watch process; effective-dated pack data |
| Merge conflicts grow with wave size | One owner per file per ticket; live-constraint migration rule; additive edits to shared files; migrations re-chained at merge |
| 290 global regulatory facts not yet verified ([UNVERIFIED.md](research/global/UNVERIFIED.md)) | Standard packs return "to verify" in the API; a Deep pack ships only after expert sign-off (E07, #8) |
| AI accuracy unproven on real documents | Shadow mode with design partners before any AI job is switched on for customers |
| Scope keeps growing | This plan's appendix is the single list; new rows enter the Build Map first |

---

## Appendix — every Build Map capability, its wave and its epic

"Backend now" is the state on `dev` on 6 Dec 2026, decided from code (routes in `openapi.json`) and from the open tickets that cite the row (`planned (#n)`); `unverified` means it could not be decided quickly and needs a check. "Screens" is the frontend wave that builds its screen. "Epic" is the epic that owns the remainder or, for built rows, the screen switch ([Waves → epics](#waves--epics)).

| # | Layer | Capability | Tier | Backend now | Backend wave | Screens | Epic |
|---|---|---|---|---|---|---|---|
| 1 | Platform foundation | Sign-up and workspace creation | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 2 | Platform foundation | Users, invitations and roles | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 3 | Platform foundation | Approval limits per user | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 4 | Platform foundation | Custom roles and field-level hiding | P1 | built (on dev: /roles) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 5 | Platform foundation | Single sign-on and two-factor login | Core v1 | partly built (/workspace/security on dev; SSO/2FA enforcement unverified) | B3B | F0 | E03 |
| 6 | Platform foundation | Audit log, global and per record | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 7 | Platform foundation | Record history and activity | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 8 | Platform foundation | Numbering series with fiscal years | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 9 | Platform foundation | Files on any record | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 10 | Platform foundation | Comments, mentions and tasks on any record | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 11 | Platform foundation | Notifications and preferences | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 12 | Platform foundation | Global search | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 13 | Platform foundation | Saved views: list, board, timeline, calendar | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 14 | Platform foundation | Excel import wizard | Core v1 | done (on dev: /imports, open-balance kinds) | B3A (merged) | F0 | E02 (FE switch) |
| 15 | Platform foundation | Export any list to Excel or CSV | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 16 | Platform foundation | Whole-workspace export and deletion | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 17 | Platform foundation | Multi-currency with exact money | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 18 | Platform foundation | Time zones | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 19 | Platform foundation | Live updates on screen | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 20 | Platform foundation | Security hardening | Core v1 | done | — (done) | F0 | E02 (FE switch) |
| 21 | Platform foundation | Data residency by region | P1 | partly built (notes on dev (/workspace/residency); cells parked) | G1 (notes) + G5 (cells) | F-P1-W1 | E06 |
| 22 | Platform foundation | Phone-friendly web | Core v1 | partly built (frontend only) | B3B | F0 | E14 |
| 23 | Platform foundation | Public API and webhooks for customers | P1 | built (on dev: /api-keys, /webhook-subscriptions) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 24 | Platform foundation | UI in other languages | P2 | partly built (frontend only) | G5 (Arabic, Spanish); P2-W2 (more) | F-P2-W2 | E14 |
| 25 | Company and setup | Company profile and letterhead | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 26 | Company and setup | Registrations per country, validated and with expiry | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 27 | Company and setup | Company bank accounts on documents | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 28 | Company and setup | Country packs: pick the countries you trade with | Core v1 | done | — (done) | F1 | E07 |
| 29 | Company and setup | Rule packs the customer can edit | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 30 | Company and setup | Onboarding wizard | Core v1 | built (on dev: /onboarding) | B3B (merged) | F1 | E02 (FE switch) |
| 31 | Company and setup | Branches, plants and warehouses | P1 | built (on dev: /locations) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 32 | Company and setup | Multi-entity groups across countries | P1 | built (on dev: /entities) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 33 | Masters | Parties with several roles | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 34 | Masters | Contacts and addresses | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 35 | Masters | Tax IDs checked by the party's country pack | Core v1 | unverified | B3B | F1 | E02 |
| 36 | Masters | Party bank accounts with second-person check | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 37 | Masters | Commercial defaults | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 38 | Masters | Per-buyer document requirements | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 39 | Masters | Party 360 view | P1 | done | — (done) | — | E02 (FE switch) |
| 40 | Masters | Merge duplicate parties | P1 | built (on dev: /parties/{id}/merge) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 41 | Masters | KYC files with expiry | P1 | built (on dev: /kyc-documents) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 42 | Masters | Credit limits and exposure | P1 | built (on dev: /parties/{id}/exposure) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 43 | Masters | Agents and commission agreements | P2 | built (on dev: /commission-agreements) | P2-W1 (merged) | F-P2-W1 | E11 |
| 44 | Masters | Products with HS codes per country | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 45 | Masters | Dangerous-goods data on products | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 46 | Masters | Packing configurations | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 47 | Masters | Units with conversions | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 48 | Masters | Price lists | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 49 | Masters | Specifications for certificates of analysis | P1 | built (on dev: /products/{id}/specs) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 50 | Masters | Product certificates and SDS with expiry | P1 | built (on dev: /products/{id}/certificates) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 51 | Masters | Approved suppliers per product | P1 | not built (no route on dev) | P1-W1 | F-P1-W1 | E02 (gap) |
| 52 | Masters | Reference data | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 53 | Sell | Enquiries with owner, source and follow-ups | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 54 | Sell | Pipeline board with values | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 55 | Sell | Cost sheet across Incoterms | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 56 | Sell | Quotation editor with versions | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 57 | Sell | Margin-floor approval | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 58 | Sell | Buyer counter-offers | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 59 | Sell | Sales order or contract | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 60 | Sell | Amend, cancel lines, short-close | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 61 | Sell | Proforma invoice as a generated document | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 62 | Sell | Order book | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 63 | Sell | Buyer PO compared with the quote | P1 | unverified | P1-W1 | F-P1-W1 | E02 (gap) |
| 64 | Sell | Sample requests and dispatch | P1 | built (on dev: /samples) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 65 | Sell | Leads from marketplaces and the website | P2 | built (on dev: /lead-sources) | P2-W1 (merged) | F-P2-W1 | E11 |
| 66 | Buy and stock | Supplier POs linked to sales orders | Core v1 | done | — (done) | F1 | E02 (FE switch) |
| 67 | Buy and stock | Supplier acknowledgement, cargo-ready date, advance | Core v1 | unverified | B3B | F1 | E02 |
| 68 | Buy and stock | Import purchase orders | P1 | not built (no route on dev) | P1-W1 | F-P1-W1 | E02 (gap) |
| 69 | Buy and stock | Goods receipt | P1 | built (on dev: /goods-receipts) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 70 | Buy and stock | Lots and batches with expiry | P1 | built (on dev: /lots) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 71 | Buy and stock | Quality checks and certificates of analysis | P1 | built (on dev: /inspections) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 72 | Buy and stock | Supplier bills and matching | P1 | built (on dev: /vendor-bills) | P1-W1 (merged) | F-P1-W1 | E02 (FE switch) |
| 73 | Buy and stock | Supplier RFQs and quote comparison | P2 | built (on dev: /supplier RFQ routes) | P2-W1 (merged) | F-P2-W1 | E11 |
| 74 | Buy and stock | Job work and subcontracting | P2 | built (on dev: /job-work-orders) | P2-W1 (merged) | F-P2-W1 | E11 |
| 75 | Ship | Shipment from sales orders | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 76 | Ship | Shipment record | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 77 | Ship | Parallel status tracks | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 78 | Ship | Shipment views | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 79 | Ship | Booking with cut-offs; rollover and cancel | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 80 | Ship | Containers | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 81 | Ship | Packing list builder | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 82 | Ship | VGM calculator and declaration | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 83 | Ship | Shipping instructions from the shipment | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 84 | Ship | Transport document record | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 85 | Ship | Milestones and tracking events | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 86 | Ship | Freight quotes and comparison | P1 | done | — (done) | — | E02 (FE switch) |
| 87 | Ship | DG declaration from product data | P1 | built (on dev: /shipments/{id}/dg-declaration) | P1-W2 (merged) | F-P1-W2 | E08 |
| 88 | Ship | Cargo insurance declaration | P1 | built (on dev: /insurance-policies) | P1-W2 (merged) | F-P1-W2 | E08 |
| 89 | Ship | Demurrage and detention free time | P1 | not built (no route on dev) | P1-W2 | F-P1-W2 | E08 |
| 90 | Ship | Import shipments with pre-alerts | P1 | planned (#86) | G1 | F-P1-W1 | E06 |
| 91 | Ship | Inland trips | P1 | built (on dev: /shipments/{id}/trips) | P1-W2 (merged) | F-P1-W2 | E08 |
| 92 | Ship | Split, merge and clone shipments | P1 | built (on dev: /shipments/merge) | P1-W2 (merged) | F-P1-W2 | E08 |
| 93 | Ship | Container load plan | P1 | built (on dev: /shipments/{id}/load-plan) | P1-W2 (merged) | F-P1-W2 | E08 |
| 94 | Ship | Live carrier tracking | P2 | built (on dev: /shipments/{id}/tracking) | P2-W2 (merged) | F-P2-W2 | E11 |
| 95 | Documents | Template engine | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 96 | Documents | Letterhead templates per document type | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 97 | Documents | Core document set from the record | Core v1 | built (on dev: /generated-documents) | B3B (merged) | F3 | E08 |
| 98 | Documents | Draft, final, revise with versions and diff | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 99 | Documents | Upload received documents | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 100 | Documents | Required documents per shipment | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 101 | Documents | Consistency view | Core v1 | built (on dev: /shipments/{id}/consistency) | B3B (merged) | F3 | E08 |
| 102 | Documents | Document sets and courier dispatch | P1 | built (on dev: /document-sets) | P1-W2 (merged) | F-P1-W2 | E08 |
| 103 | Documents | Per-buyer template variants | P1 | built (on dev: /templates/{type}/variants) | P1-W2 (merged) | F-P1-W2 | E08 |
| 104 | Documents | Certificates of origin, including preferential | P1 | built (on dev: /origin-worksheets, origin certificates) | P1-W2 (merged) | F-P1-W2 | E08 |
| 105 | Documents | Labels and shipping marks | P1 | not built (no route on dev) | P1-W2 | F-P1-W2 | E08 |
| 106 | Documents | Legalisation and attestation tracking | P1 | built (on dev: /shipments/{id}/legalisations) | P1-W2 (merged) | F-P1-W2 | E08 |
| 107 | Documents | Documents in the buyer's language | P1 | planned (#142) | G4 | F-P1-W2 | E08 |
| 108 | Documents | Digital signature on documents | P1 | partly built (/me/signature on dev; signing flow unverified) | P1-W2 | F-P1-W2 | E08 |
| 109 | Documents | Self-serve template designer | P2 | unverified | P2-W2 | F-P2-W2 | E11 |
| 110 | Customs and compliance | Broker job | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 111 | Customs and compliance | Review the broker's draft field by field | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 112 | Customs and compliance | Export declaration record per country | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 113 | Customs and compliance | Standing registrations per country | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 114 | Customs and compliance | Import declaration, duty and tax | P1 | unverified | G1 | F-P1-W1 | E06 |
| 115 | Customs and compliance | Sanctions and denied-party screening log | P1 | done (on dev: /screenings) | G1 (merged) | F-P1-W2 | E06 |
| 116 | Customs and compliance | Export control classification and licences | P1 | built (on dev: /export-licences) | G2 (merged) | F-P1-W2 | E06 |
| 117 | Customs and compliance | Destination requirement packs | P1 | planned (#132) | G3 | F-P1-W2 | E06 |
| 118 | Customs and compliance | FTA origin worksheets | P1 | built (on dev: /origin-worksheets) | P1-W2 (merged) | F-P1-W2 | E06 |
| 119 | Customs and compliance | Landed cost for imports | P1 | planned (#103) | G1 | F-P1-W1 | E06 |
| 120 | LC and bank | LC record, by hand or from MT700 | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 121 | LC and bank | Amendments | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 122 | LC and bank | LC scrutiny checklist | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 123 | LC and bank | Utilisation and countdowns | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 124 | LC and bank | Bank submissions | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 125 | LC and bank | Discrepancies and resolution | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 126 | LC and bank | Acceptance and maturity | Core v1 | done | — (done) | F4 | E02 (FE switch) |
| 127 | LC and bank | LC terms sheet before the LC is opened | P1 | built (on dev: /lc-terms-sheets) | P1-W1 (merged) | F-P1-W1 | E10 |
| 128 | LC and bank | Import LC as applicant | P1 | unverified | P1-W1 | F-P1-W1 | E10 |
| 129 | LC and bank | Transferable and back-to-back LCs | P2 | unverified | P2-W1 | F-P2-W1 | E11 |
| 130 | LC and bank | Guarantees and standby LCs | P2 | built (on dev: /bank-guarantees) | P2-W1 (merged) | F-P2-W1 | E11 |
| 131 | LC and bank | Trade finance facilities | P2 | built (on dev: /bank-facilities) | P2-W1 (merged) | F-P2-W1 | E11 |
| 132 | Money | Commercial invoices with tax treatment per pack | Core v1 | partly built (invoices and e-invoice references on dev; tax treatment in every pack open) | G1 (`invoice-tax`) | F5 | E06 |
| 133 | Money | Receipts with bank charges and short payments | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 134 | Money | Allocation across invoices | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 135 | Money | Advances against orders | Core v1 | built (on dev: /advances) | B3B (merged) | F5 | E02 (FE switch) |
| 136 | Money | Receivables ageing | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 137 | Money | Payment reminders | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 138 | Money | Credit and debit notes | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 139 | Money | FX rates and realised gain or loss | Core v1 | built (on dev: /fx-rates) | B3B (merged) | F5 | E02 (FE switch) |
| 140 | Money | Vendor bills and shipment costs | P1 | built (on dev: /vendor-bills) | P1-W3 (merged) | F-P1-W3 | E09 |
| 141 | Money | Profit per order and shipment | P1 | unverified | P1-W3 | F-P1-W3 | E09 |
| 142 | Money | Forward contracts | P1 | built (on dev: /fx-contracts) | P1-W3 (merged) | F-P1-W3 | E09 |
| 143 | Money | Bank statement import and matching | P1 | planned (#266) | P1-W3 | F-P1-W3 | E09 |
| 144 | Money | Commissions payable | P2 | unverified | P2-W1 | F-P2-W1 | E11 |
| 145 | Close-out: proceeds, refunds and incentives | Export-proceeds register with pack deadlines | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 146 | Close-out: proceeds, refunds and incentives | Refund and incentive tracker | Core v1 | partly built (/incentives, /ebrcs on dev; US drawback and CN refund unverified) | B3B; G2 (US drawback), G3 (CN refund) | F5 | E09 |
| 147 | Close-out: proceeds, refunds and incentives | Matching payments to shipments | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 148 | Close-out: proceeds, refunds and incentives | Proof of proceeds | Core v1 | done | — (done) | F5 | E02 (FE switch) |
| 149 | Close-out: proceeds, refunds and incentives | Compliance calendar | P1 | built (on dev: /compliance/calendar) | P1-W2 (merged) | F-P1-W2 | E09 |
| 150 | Close-out: proceeds, refunds and incentives | Extension and write-off requests | P1 | built (on dev: /realisation-requests) | P1-W2 (merged) | F-P1-W2 | E09 |
| 151 | Close-out: proceeds, refunds and incentives | Refund rates as dated pack data in costing | P1 | built (on dev: /costing/calculate) | P1-W1 (merged) | F-P1-W1 | E09 |
| 152 | Close-out: proceeds, refunds and incentives | Duty-relief licence ledgers | P1 | built (on dev: /licences) | P1-W2 (merged) | F-P1-W2 | E09 |
| 153 | Close-out: proceeds, refunds and incentives | E-scrips | P1 | built (on dev: /scrips) | P1-W2 (merged) | F-P1-W2 | E09 |
| 154 | Risk and claims | Fraud guard | Core v1 | done | — (done) | F3 | E02 (FE switch) |
| 155 | Risk and claims | Claims | P1 | built (on dev: /claims) | P1-W3 (merged) | F-P1-W3 | E09 |
| 156 | Risk and claims | Cargo insurance claims | P1 | unverified | P1-W3 | F-P1-W3 | E09 |
| 157 | Risk and claims | Credit insurance | P1 | unverified | P1-W3 | F-P1-W3 | E09 |
| 158 | Risk and claims | Returns and re-imports | P2 | built (on dev: /returns) | P2-W1 (merged) | F-P2-W1 | E11 |
| 159 | Collaboration | Email and WhatsApp from any record | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 160 | Collaboration | Message templates per action and language | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 161 | Collaboration | Shared inbox linked to records | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 162 | Collaboration | Communication log per record | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 163 | Collaboration | Tasks and My tasks | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 164 | Collaboration | Deadline alerts | Core v1 | done | — (done) | F2 | E02 (FE switch) |
| 165 | Collaboration | Calls and meetings log | P1 | built (on dev: /interactions) | P1-W3 (merged) | F-P1-W3 | E10 |
| 166 | Collaboration | Playbooks | P1 | built (on dev: /playbooks) | P1-W3 (merged) | F-P1-W3 | E10 |
| 167 | Collaboration | Share links | P1 | built (on dev: /share-links) | P1-W3 (merged) | F-P1-W3 | E10 |
| 168 | Collaboration | Buyer and supplier tickets | P2 | built (on dev: /cases) | P2-W1 (merged) | F-P2-W1 | E11 |
| 169 | Collaboration | Portals for buyers, suppliers, brokers and forwarders | P2 | planned (#182) | P2-W1 | F-P2-W1 | E11 |
| 170 | Insight | Operations home on real data | Core v1 | done | — (done) | F6 | E02 (FE switch) |
| 171 | Insight | Owner dashboard with alerts | Core v1 | built (on dev: /dashboards/owner) | B3B (merged) | F6 | E10 |
| 172 | Insight | Report catalogue with export | Core v1 | done (on dev: /reports, /exports) | B3A (merged) | F6 | E02 (FE switch) |
| 173 | Insight | LC, sales, margin, freight and licence reports | P1 | unverified | P1-W3 | F-P1-W3 | E10 |
| 174 | Insight | Scheduled reports by email | P1 | planned (#264) | P1-W3 | F-P1-W3 | E10 |
| 175 | Integrations | Gmail and Outlook | Core v1 | done | — (done) | F6 | E02 (FE switch) |
| 176 | Integrations | WhatsApp Business | Core v1 | done | — (done) | F6 | E02 (FE switch) |
| 177 | Integrations | Tally sync | Core v1 | done (on dev: /bridge/tally, /integrations/tally) | B3A (merged) | F6 | E02 (FE switch) |
| 178 | Integrations | Zoho Books, Xero and QuickBooks sync | P1 | planned (#329) | P1-W3 | F-P1-W3 | E10 |
| 179 | Integrations | Carrier tracking providers | P2 | built (on dev: /shipments/{id}/tracking) | P2-W2 (merged) | F-P2-W2 | E11 |
| 180 | Integrations | Government data files | P1 | planned (#339) | P1-W3 | F-P1-W3 | E10 |
| 181 | Integrations | Sanctions list provider | P1 | done (on dev: /screening-lists) | G1 (merged) | F-P1-W3 | E06 |
| 182 | Integrations | Bank feeds | P2 | blocked on the owner (#327) | P2-W2 | F-P2-W2 | E11 |
| 183 | Integrations | E-signature provider | P2 | blocked on the owner (#328) | P2-W2 | F-P2-W2 | E11 |
| 184 | Integrations | Cloud drives | P2 | planned (#332) | P2-W2 | F-P2-W2 | E11 |
| 185 | AI layer | AI switches per deployment and workspace | AI | done | — (done) | F7 | E05 |
| 186 | AI layer | Approvals queue | AI | done | — (done) | F7 | E05 |
| 187 | AI layer | Autonomy policies and earned autonomy | AI | done | — (done) | F7 | E05 |
| 188 | AI layer | Smart inbox | AI | done | — (done) | F7 | E05 |
| 189 | AI layer | Document reading | AI | done | — (done) | F7 | E05 |
| 190 | AI layer | Document check | AI | done | — (done) | F7 | E05 |
| 191 | AI layer | RFQ analysis and draft quotation | AI | done | — (done) | F7 | E05 |
| 192 | AI layer | Document drafting | AI | done | — (done) | F7 | E05 |
| 193 | AI layer | Follow-ups | AI | done | — (done) | F7 | E05 |
| 194 | AI layer | Collections and refund blockers | AI | done | — (done) | F7 | E05 |
| 195 | AI layer | Tracking intelligence | AI | done | — (done) | F7 | E05 |
| 196 | AI layer | Freight quote reading | AI | done | — (done) | F7 | E05 |
| 197 | AI layer | Exception planner | AI | done | — (done) | F7 | E05 |
| 198 | AI layer | Purser chat | AI | done | — (done) | F7 | E05 |
| 199 | AI layer | Memory and learning from edits | AI | done | — (done) | F7 | E05 |
| 200 | AI layer | Skills with eval gating | AI | done | — (done) | F7 | E05 |
| 201 | AI layer | Eval harness and CI gate | AI | done | — (done) | F7 | E05 |
| 202 | AI layer | Questions answered as reports | AI | planned (#99) | AG2 | F7 | E05 |
| 203 | AI layer | Shadow mode and accuracy dashboard | AI | built (on dev: /ai/accuracy) | AG1 (merged) | F7 | E05 |
| 204 | AI layer | Voice notes and calls into records | AI | planned (#127) | AG3 | F7 | E05 |
| 205 | Running EximFlow as a business | Landing site and pricing page | Business | partly built | BIZ (landing; your accounts) | landing/ops | E01 (owner accounts; landing repo) |
| 206 | Running EximFlow as a business | Billing and subscriptions | Business | planned (#187) | G4 (`billing-global`; provider decision) | landing/ops | E13 |
| 207 | Running EximFlow as a business | Customer screening at sign-up | Business | unverified | B3B | F0 | E03 |
| 208 | Running EximFlow as a business | Onboarding and migration service | Business | not planned yet | BIZ (service; tools exist) | landing/ops | E01 (owner process) |
| 209 | Running EximFlow as a business | Help centre, guides and support desk | Business | not planned yet | BIZ (docs site + desk tool) | landing/ops | E01 (landing repo; tool decision) |
| 210 | Running EximFlow as a business | Regulatory watch | Business | planned (#168) | BIZ (process + tooling) | landing/ops | E01 (owner process; AI part is E05) |
| 211 | Running EximFlow as a business | Pack coverage page | Business | not planned yet | G5 (data) + landing page | landing/ops | E07 (landing page in the landing repo) |
| 212 | Running EximFlow as a business | Security and privacy programme | Business | partly built | BIZ (documents now; audit later) | landing/ops | E12 (owner signs) |
| 213 | Running EximFlow as a business | Monitoring, backups and status page | Business | partly built | BIZ (ops; tool decision) | landing/ops | E12 (cloud parked (ADR 0250 §7)) |
| 214 | Running EximFlow as a business | Partner programme | Business | not planned yet | BIZ (owner) | landing/ops | E01 (owner) |
| 215 | Running EximFlow as a business | Product analytics and feedback loop | Business | not planned yet | BIZ (code; tool decision) | landing/ops | E01 (tool decision) |

