# EximFlow decisions register

*3 Dec 2026. One list of every product, business and service decision that waits on the owner, and
of the decisions already made. Decisions made on 1–3 Dec 2026 are recorded in
[ADR 0250](../adr/0250-owner-decisions-2026-12.md); where a planning document disagrees with it,
ADR 0250 wins.*

**How to use this register**

- **Open** rows wait on the owner (or on someone the owner names). Each row gives the options and
  the recommendation the source document already gave, quoted where possible, or "None given".
- When the owner decides, the row moves to **Decided** with the date and the ADR or ticket that
  records it. Nothing is deleted.
- `#n` is an issue in `kushalninjatech/eximflow-backend`. "#351" is the roadmap index ("Decisions
  waiting on the owner").
- "(U)" means a figure the source marks unverified.

## Open

### Process and access

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-OPS-1 | May the orchestrator merge backend pull requests, and will the owner run `gh auth login --scopes repo,project` as kushalninjatech so the project board can be kept current? | Grant both; grant the board scope only and keep merging by the owner; keep both with the owner | None given | Owner | #1 and every pull request (merges to `dev`); the GitHub Projects board | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351), "Decisions waiting on the owner" |
| D-AUTH-1 | Create the Clerk development instance (and later the production instance) and share its keys? | Owner creates the development instance now; create both now; keep the fake sign-in until launch | None given | Owner | #43; real sign-in in E03 (#4) | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351); [SCOPE_OF_WORK](SCOPE_OF_WORK.md) §10 "Dependencies" (Clerk) |

### Infrastructure (parked by ADR 0250 decision 7)

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-INF-1 | Approve a staging environment on AWS? | Approve staging on AWS (ADR 0069); another host; stay parked | Source: "Approve staging first". Parked: the owner reopens it ("we'll discuss later") | Owner | BUILD_PLAN stage 2 exit (13 steps through the UI on staging); E12 (#13) deployment | [BUILD_PLAN](BUILD_PLAN.md) §9 row 1 and §4 stage 2 |
| D-INF-2 | Which production cells open at launch? | Five launch cells in-1, eu-1, us-1, me-1, ap-1 (about US$3.3–5k a month, (U)); fewer cells; cells only on demand | Source: "in-1, eu-1, us-1, me-1, ap-1 … ca-1, my-1, au-1 and sa-1 on the first contract that needs them". Parked | Owner | Going live; tenant-to-cell routing | [BUILD_PLAN](BUILD_PLAN.md) §9 row 1; [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 2 and §5.8 |
| D-INF-3 | Open AWS accounts for the SES system mailer and KMS key encryption? | Open them now; another mail or key provider; keep the fakes while cloud is parked | None given (cloud is parked) | Owner | #85, #87 (E12) | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351); [ADR 0069](../adr/0069-aws-deployment-per-cell.md) |
| D-ADR-1 | Approve ADR 0069 (AWS deployment, one cell per region on ECS Fargate)? | Approve; amend; keep proposed | Keep it proposed while cloud is parked (ADR 0250 decision 7) | Owner | E12 deployment work; D-INF-1, D-INF-2 | [ADR 0069](../adr/0069-aws-deployment-per-cell.md) "Status" |
| D-ADR-2 | Approve ADR 0070 (self-hosted Langfuse, one per cell), the "Langfuse hosting" paid service? | Self-host per cell; Langfuse's hosted service; keep proposed | Source: "Switch on Composio and LLM keys for design partners; the rest per wave". Parked with cloud | Owner | LLM tracing outside development | [ADR 0070](../adr/0070-langfuse-self-hosting.md) "Status"; [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 |

### Billing (provider-agnostic by ADR 0250 decision 8)

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-BIL-1 | Payment provider for subscriptions | Stripe; Razorpay; Paddle (merchant of record) | Decide with the CA; code is provider-agnostic (E13). The earlier "A merchant of record (Paddle) at launch" stays an option | Owner, with the CA | E13 activation: #303, #304, #305, #288 | [BUILD_PLAN](BUILD_PLAN.md) §9 row 2; [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 4 and §5.10 |
| D-BIL-2 | Confirm tax on EximFlow's own invoices: Indian GST for Indian customers; zero-rated export of services with reverse-charge wording for foreign business customers | Confirm as recorded; amend on the CA's advice | Confirm with the owner's chartered accountant before the first paid invoice | Owner's CA | #224, #238 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 8; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-BIL-3 | Plan prices (a fixed monthly price per plan) | Price per plan and currency; trial length | None given | Owner | E13 (#14) activation; #288 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351); [ADR 0214](../adr/0214-ai-usage-meters-and-allowances.md) "Status" ("prices stay the owner's decision") |
| D-BIL-4 | Seller details printed on EximFlow's own tax invoices (legal name and tax identifiers) | The owner supplies them; invoices stay in test mode until then | None given | Owner, with the CA | #238, #224 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |

### Paid services and vendor accounts

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-SVC-1 | Switch on Composio (Gmail, Outlook and WhatsApp Business connections)? | Now; for design partners only; later | "Switch on Composio and LLM keys for design partners; the rest per wave" | Owner | Real email and WhatsApp intake (E05, E12) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 |
| D-SVC-2 | Model API keys for two model families, and an eval budget | Anthropic plus OpenAI; Anthropic plus Google; budget per month | "Switch on Composio and LLM keys for design partners; the rest per wave" | Owner | #63; every AI gate (`evals/gates.yaml` counts "not run" as not met) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-SVC-3 | Container tracking data: Terminal49, and activating ShipsGo | Terminal49; ShipsGo; both; manual milestones only | "the rest per wave" | Owner | #321; live tracking (E11) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-SVC-4 | E-signature vendor | None named in the sources | "the rest per wave" | Owner | #328 | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-SVC-5 | Bank-feed vendor | None named in the sources | None given | Owner | #327 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-SVC-6 | Support desk tool | None named in the sources | "the rest per wave" | Owner | BUILD_PLAN stage 4 (help centre) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 and §4 stage 4 |
| D-SVC-7 | Status page service | None named in the sources | "the rest per wave" | Owner | BUILD_PLAN stage 4 (status page) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 and §4 stage 4 |
| D-SVC-8 | Product analytics tool | None named in the sources | "the rest per wave" | Owner | Build Map row 215 ("Product analytics and feedback loop") | [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 and appendix row 215 |
| D-SVC-9 | Register developer apps with Zoho, Xero and Intuit | All three now; one at a time as customers ask; later | None given | Owner | #335, #336, #337 (E10) | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-TAL-1 | Windows code-signing certificate and a Tally Prime test instance | Buy now; buy when the first Tally customer signs | "Buy the certificate when the first Tally customer signs" | Owner | Tally pilot (accounting sync, E10) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 8 |

### Customers, experts and regulatory facts

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-BIZ-1 | Who are the 3–5 design partners (real traders, in more than one country)? | Named companies; how many per country | "Needed for real AI accuracy numbers (shadow mode)" | Owner | BUILD_PLAN stage 3; switching AI jobs on (E05, #6); D-AI-5 | [BUILD_PLAN](BUILD_PLAN.md) §9 row 4 and §4 stage 3 |
| D-REG-1 | Who reviews the India facts in VERIFY.md (customs formats, e-BRC file, RBI realisation periods, AD code, RoDTEP cap, ITC-HS licence)? | One customs broker and one banker; an expert per item | "One review with a customs broker and a banker, using `docs/reference/VERIFY.md`" | Owner | India pack completed to Deep (#298, #347); C4–C6 live with customers | [BUILD_PLAN](BUILD_PLAN.md) §9 row 6; [VERIFY.md](../reference/VERIFY.md) |
| D-REG-2 | A GST practitioner to check India's e-invoice (IRP) and e-way bill upload files | Name one now; after the files are built | None given | Owner | #340 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-REG-3 | How pack data tells "read on a primary source" (ADR 0230 `verified`) apart from "signed off by a qualified person" (ADR 0250 decision 9) | Keep ADR 0230's status and add a sign-off record; rename the status; treat every fact as unverified until sign-off | None given | Owner, on the orchestrator's proposal | #21 (pack tiers with verification state); Deep sign-off in E07 (#8, #298) | [ADR 0230](../adr/0230-pack-framework-v2.md) §2; [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 9 |
| D-GLB-8 | Experts and legal per Deep pack (26 packs by ADR 0250) | A customs broker and an indirect-tax adviser per pack; regional advisers covering several packs | "A customs broker and an indirect-tax adviser per Deep pack. A legal opinion on the records-in-country rules (CA, MY, SA, DE). DPA templates per region (VN dossier, TR notification, EG and MA authorisations)" | Owner | Deep sign-off for every pack: E07 (#8), E07-APAC (#298) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 8; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |

### Global scope

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-GLB-3 | E-invoicing scope on day one | Record the government reference only; become an issuer (UAE accredited provider, Peppol access point, ZATCA, IRP) | "Day 1: record references only, never issue or clear. Becoming an e-invoice issuer … is a later product line" (recommend keeping it) | Owner | E06 (#7) invoice tax; #340 | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 3 and §5.3 |
| D-GLB-5 | Who is refused at sign-up | Comprehensively sanctioned jurisdictions only; those plus Russia and Belarus; serve Russia and Belarus with screening | "Comprehensively sanctioned jurisdictions (list (U)); decide Russia and Belarus" | Owner, with counsel | Customer screening at sign-up (Build Map row 207); screening in E06 (#7) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 5 and §3 "Not served" |
| D-GLB-6 | Sanctions and denied-party screening data (the "sanctions data" paid service) | Free official lists; an OpenSanctions OEM licence; a commercial list vendor | "Start with the free official lists; revisit an OpenSanctions OEM licence when match quality or coverage needs it" | Owner | Screening (E06, ADR 0234) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 6; [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 |
| D-GLB-7 | China: how Chinese-resident tenants are hosted (CN pack data is Deep by ADR 0250 decision 2) | Partner data in ap-1 only; an AWS China account, an ICP licence and a Chinese UI | "Partner data in `ap-1` now. Chinese-resident tenants only with an AWS China account, an ICP licence and a Chinese UI (separate decision)" | Owner | Sign-up of Chinese-resident tenants; CN pack in E07-APAC (#298) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 7 and §5.8 |
| D-GLB-9 | UI languages after English | Arabic and Spanish first; another order | "Arabic and Spanish, then Portuguese, Simplified Chinese and French" | Owner | Languages in E14 (#15) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 9 and §5.9 |
| D-GLB-10 | Tier for countries not named Deep in ADR 0250 (KE, NG, EG Standard; MA, PK, NZ and the rest Basic today) | Keep GLOBAL_PLAN §3's tiers; raise some to Deep | None given | Owner | Scope of E07 (#8) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §3; [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 2 |
| D-GLB-11 | Malaysia keeps business records in the country: open a Malaysian region for Malaysian tenants? | Open my-1; hold records elsewhere with authorisation; wait for the first contract | Source: my-1 opens "on demand" with the first contract that needs it (ITA s.82(8)) | Owner | #212 | [GLOBAL_PLAN](GLOBAL_PLAN.md) §5.8 "On demand"; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-GLB-12 | May EximFlow redistribute India's ITC-HS list inside the product? | Ship the list; link to the official source only; customers load it | None given | Owner | #347 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |

### Agentic AI (ADR 0210 §14, AI-agentic §10)

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-ADR-3 | Accept or amend ADR 0210 (agentic architecture) | Accept with the §14 items still open; amend; keep proposed | Accept it with the §14 items open: ADRs 0211, 0212 and 0214 build on it, are accepted and are in code | Owner | E05 (#6) | [ADR 0210](../adr/0210-agentic-architecture.md) "Status"; [BUILD_PLAN](BUILD_PLAN.md) §9 row 5; [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |
| D-AI-1 | Are any outward actions automatic in v1? | None; only gate rows 1–3; more | "Yes, only gate rows 1–3 (template reminders to forwarders, suppliers, brokers), and only after the gate passes on that workspace's own data" | Owner | Autonomy gates in E05 (#23) | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 1; [AI-agentic](../plans/AI-agentic.md) §10 item 1 |
| D-AI-2 | WhatsApp provider for the platform number, and a legal read of Meta's terms §4.7 on AI | Meta Cloud API directly; a business solution provider | "Meta Cloud API directly behind our port, one number per cell; counsel confirms the 'ancillary' reading before launch" | Owner, with counsel | #124 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 2; [AI-agentic](../plans/AI-agentic.md) §10 item 2 |
| D-AI-3 | Speech-to-text vendor (paid) | `gpt-transcribe`; Google Chirp 3; ElevenLabs Scribe v3 | "Choose after a 200-note synthetic eval (Hinglish, Arabic, Spanish, Mandarin) … require in-region processing for EU/IN cells" | Owner | #118, #127 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 3; [AI-agentic](../plans/AI-agentic.md) §10 item 3; [BUILD_PLAN](BUILD_PLAN.md) §9 row 3 |
| D-AI-4 | AI pricing on the nine meters | Plan allowances with overage meters; per-use prices; AI included in plan prices | "Plan allowances with one headline overage meter (`ai_managed_records`) plus `document_pages_read`; shadow mode free; no charge for `needs_review` re-reads by a person" | Owner | AI prices in E13 (#14); ADR 0214 meters | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 4; [AI-agentic](../plans/AI-agentic.md) §10 item 4 |
| D-AI-5 | Publish AI accuracy numbers? | Publish; publish per customer only; do not publish | "Yes, under the §6 rules, with design partners' written opt-in" | Owner | #172 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 5; [AI-agentic](../plans/AI-agentic.md) §10 item 5 |
| D-AI-6 | Defaults for other companies' AI systems: the MCP server and A2A | MCP on or off by plan, read-only or read-write; A2A on or off | "MCP server on for paid plans with read-only scope by default; A2A off by default, enabled per party after verification" | Owner | #152, #156 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 6; [AI-agentic](../plans/AI-agentic.md) §10 item 6 |
| D-AI-7 | Disclosure line on messages sent automatically | A short "sent automatically" line; no line | "A short 'sent automatically by <company>'s system' line on `act_then_tell` messages and A2A replies; counsel to check the EU AI Act transparency duty (Art. 50) for EU cells" | Owner, with counsel | Automatic sending (D-AI-1); #156 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 7; [AI-agentic](../plans/AI-agentic.md) §10 item 7 |
| D-AI-8 | Who accepts country-pack change proposals? | The owner alone; the owner plus a paid advisor per region | "The owner plus one paid advisor per region (customs broker or trade lawyer), named per pack" | Owner | #171 | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 8; [AI-agentic](../plans/AI-agentic.md) §10 item 8 |
| D-AI-9 | Golden sets from customer corrections | Opt-in clause, anonymised, outside the repository; synthetic data only | "Opt-in clause in design-partner agreements; anonymised; kept outside the repository" | Owner | Eval golden sets beyond synthetic data (E05) | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 9; [AI-agentic](../plans/AI-agentic.md) §10 item 9 |
| D-AI-10 | Model providers' data terms | Zero-data-retention agreements first; standard terms | "Zero-data-retention agreements with each LLM and STT provider before real customer data flows" | Owner | Real customer data reaching any model (design partners, D-BIZ-1) | [ADR 0210](../adr/0210-agentic-architecture.md) §14 item 10; [AI-agentic](../plans/AI-agentic.md) §10 item 10 |
| D-AI-11 | Machine capacity for parallel work | Two machines (one core wave and one AI wave at a time); accept that AI waves slow the core | "Two machines (one core wave and one AG wave at a time), or accept that AG waves slow the core and frontend critical path" | Owner | Pace of E05 (#6) beside the core epics | [AI-agentic](../plans/AI-agentic.md) §10 item 11 |
| D-AI-12 | Protection and retention of stored model inputs and outputs (`llm_calls`) | Encrypt at field level; stop storing content; keep as today | "encrypted, 90-day content retention" | Owner | #120 | [#351](https://github.com/kushalninjatech/eximflow-backend/issues/351) |

### Core product assumptions ("assumed, confirm")

| ID | Question | Options | Recommendation | Who decides | Blocks | Source |
|---|---|---|---|---|---|---|
| D-CPC-2 | Inventory depth | Light stock; a warehouse management system | Assumed, confirm: "Light: lots/batches, allocation, expiry. No WMS or production planning" | Owner | Stock scope of the P1 epics (E08 #9, E09 #10) | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §8 D2 |
| D-CPC-3 | Accounting | A general ledger; voucher sync only | Assumed, confirm: "No general ledger. Tally (then Zoho) voucher sync" | Owner | Accounting sync in E10 (#11): #335, #336, #337 | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §8 D3 |
| D-CPC-4 | Document templates | Fixed templates with letterhead; per-buyer variants; a designer | Assumed, confirm: "P0: a fixed, high-quality template per document with tenant letterhead and field overrides. P1: per-buyer variants. P2: designer" | Owner | Template work in E08 (#9) and E11 (#12) | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §8 D4 |
| D-CPC-7 | Re-order the build brief (BUILD_PROMPT §16) | Re-order to C0–C7; replace the milestone order with the epics (ADR 0250 decision 5) | Assumed, confirm: "The C0–C7 order for §16 is still to amend" | Owner | #227 (BUILD_PROMPT update) | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §8 D7 |

## Decided

| ID | Decision | Date | Recorded in | Closes | Source it replaces |
|---|---|---|---|---|---|
| DEC-1 | Global from day one; India is one country pack among many | 2026-12-01 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 1; ADR 0003 | CORE_PRODUCT_CHECKLIST §8 D1 | "India first" statements (ADR 0250 decision 1) |
| DEC-2 | Every major trading country is a Deep pack (HK first, its own pack; UAE, EU, US, CA, MX, UK, CH, TR, SA, CN, JP, KR, TW, SG, TH, VN, MY, ID, PH, BD, LK, AU, BR, ZA; India completed) | 2026-12-02, 2026-12-03 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 2 | GLOBAL_PLAN §8 decision 1 (tiering) | [GLOBAL_PLAN](GLOBAL_PLAN.md) §3 |
| DEC-3 | All agentic AI built from day one with manual twins; switched on per job when shadow-mode accuracy passes its gate | 2026-12-02 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 3; ADR 0080, 0212 | CORE_PRODUCT_CHECKLIST §8 D6 | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §1; [SCOPE_OF_WORK](SCOPE_OF_WORK.md) §10 |
| DEC-4 | Build all 215 Build Map rows plus N1–N20 and the G items; nothing dropped | 2026-12-02 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 4 | — | [BUILD_PLAN](BUILD_PLAN.md) appendix ("not planned yet") |
| DEC-5 | Work is ticket-driven: GitHub Issues and Projects, epics E01–E14 | 2026-12-03 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 5 | — | [BUILD_PLAN](BUILD_PLAN.md) §8 |
| DEC-6 | Git flow: ticket branch → pull request → `dev` → `stage` → `main` (production); branches kept | 2026-12-03 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 6 | — | [BUILD_PLAN](BUILD_PLAN.md) §8 |
| DEC-7 | Cloud and hosting parked; ADR 0069 and 0070 stay proposed | 2026-12-02 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 7 | Parks D-INF-1, D-INF-2, D-INF-3, D-ADR-1, D-ADR-2 | [BUILD_PLAN](BUILD_PLAN.md) §9 row 1; [GLOBAL_PLAN](GLOBAL_PLAN.md) §8 decision 2 |
| DEC-8 | Billing provider-agnostic: fixed monthly plans; provider chosen later with the CA; GST for Indian customers, zero-rated export of services abroad | 2026-12-02 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 8 | GLOBAL_PLAN §8 decision 4 (leaves D-BIL-1 to D-BIL-4 open) | [BUILD_PLAN](BUILD_PLAN.md) §9 row 2; [GLOBAL_PLAN](GLOBAL_PLAN.md) §5.10 |
| DEC-9 | Only a qualified person marks a regulatory fact verified; no AI model, automation or AI coding session does | 2026-12-03 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 9 | — | — |
| DEC-10 | Claude Sonnet builds most tickets with a blind Claude Opus review; Claude Opus builds `risk:high` tickets | 2026-12-03 | [ADR 0250](../adr/0250-owner-decisions-2026-12.md) decision 10 | — | — |
| DEC-11 | Shipment status as parallel tracks | 2026-12-01 | [ADR 0071](../adr/0071-shipment-status-tracks.md) | CORE_PRODUCT_CHECKLIST §8 D5 | [CORE_PRODUCT_CHECKLIST](CORE_PRODUCT_CHECKLIST.md) §8 D5 |
