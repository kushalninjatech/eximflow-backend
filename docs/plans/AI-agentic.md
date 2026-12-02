# AI-agentic build plan: AG1–AG6

*2 Dec 2026. Implements [ADR 0210](../adr/0210-agentic-architecture.md) (proposed). It replaces the "AI waves" (AI-1..AI-3) in [BUILD_PLAN.md](../product/BUILD_PLAN.md) §5. Reserved numbers are migrations 0120–0129 and ADRs 0211–0219. Read it with `CLAUDE.md` (the 12 hard rules), `docs/AGENT_BRIEF.md` and ADRs 0002, 0013, 0016, 0026, 0027, 0046, 0058, 0059, 0062 and 0080.*

---

## 1. Rules every AG wave follows

1. **The twin attaches to a manual feature.** Every AI twin speeds up a manual feature that is already on `main`, or that its wave depends on. Each agent ships two acceptance tests:
   - **AI on**: the AI path, with the fake provider scripted from synthetic ground truth;
   - **AI off**: the feature switched off, the manual path working unchanged, and no model call (asserted on the fake provider's call log).
2. **Feature, task and endpoint wiring.** A new job names its feature key in `tasks.yaml`. Each new AI endpoint depends on `require_ai(feature)`. Each new feature key extends the `ai_feature_settings.feature` CHECK constraint (ADR 0080).
3. **Shadow mode and metering.** A new job must run in `shadow` mode (§3 N6) and emit its meter (§3 N8). A job that cannot run in shadow does not ship.
4. **Safety rules from ADR 0210.**
   - Untrusted text is read only by tool-less readers.
   - Desks only choose among candidates built by code.
   - Outward actions go through `ApprovalService.propose`. Internal AI writes go through `AIGateway`.
   - Nothing on the never list (ADR 0210 §11) gains a path.
5. **Migrations.** Each wave's schema is committed first by the lead as one **wave base migration**, written from the wave's ADR, before the agents branch. AG1 is the exception: its agents are independent and own one migration each. Migrations that extend shared CHECK lists (action types, automations, risk flags, feature keys, channels) extend the live constraint and downgrade only their own values (HANDOFF §7).
6. **Data.** Synthetic data only (hard rule 10). Real-model evals run only where two model families have keys (§8).

## 2. Inventory: every Build Map capability and its AI twin

"none — deterministic" means rules, validators, arithmetic or lookups do the job, and a model would add risk without value. "none — never" means the AI must not do it (ADR 0210 §11). "Existing" means the twin is on `main` (Build Map layer 16). Feature keys are in `code`. The wave is where new AI work lands.

Summary of the 215 rows:

| Kind of row | Count |
|---|---|
| AI twin (existing, extended or new) | 144 |
| None, deterministic | 60 |
| None, never | 8 |
| Out of product scope | 3 |

| # | Capability | Tier | AI twin | Wave |
|---|---|---|---|---|
| 1 | Sign-up and workspace creation | v1 | none — deterministic | — |
| 2 | Users, invitations and roles | v1 | none — deterministic; every AI tool runs with the member's role (ADR 0058) | — |
| 3 | Approval limits per user | v1 | none — never sets limits; limits also govern phone approvals (`phone_approval_limit`) | AG3 |
| 4 | Custom roles and field-level hiding | P1 | none — deterministic; desk snapshots, Purser and MCP results apply field hiding before any model call | AG1, AG4 |
| 5 | Single sign-on and two-factor login | v1 | none — deterministic; it is the step-up for tier B/C phone approvals | AG3 |
| 6 | Audit log | v1 | none — deterministic; every AI write is audited as actor `ai:<job or desk>` | AG1 |
| 7 | Record history and activity | v1 | Desk turns appear in history ("Documentation desk chased the BL draft") | AG2 |
| 8 | Numbering series with fiscal years | v1 | none — deterministic | — |
| 9 | Files on any record | v1 | Existing: Document reading on upload (`document_reading`) | — |
| 10 | Comments, mentions and tasks on any record | v1 | Desks add tasks (source `ai`); owner voice notes become tasks (`voice_notes`) | AG2, AG3 |
| 11 | Notifications and preferences | v1 | none — deterministic; also delivered over the owner WhatsApp channel; "told you" digest | AG1, AG3 |
| 12 | Global search | v1 | Existing: Purser search tools | — |
| 13 | Saved views | v1 | A question answered as a report can be saved as a view (`report_questions`) | AG2 |
| 14 | Excel import wizard | v1 | Existing: Import mapping (`import_column_mapping`); new import kinds register their column schemas | — |
| 15 | Export any list to Excel or CSV | v1 | none — deterministic | — |
| 16 | Whole-workspace export and deletion | v1 | none — never (AI never deletes) | — |
| 17 | Multi-currency with exact money | v1 | none — deterministic (AI never converts or assumes FX) | — |
| 18 | Time zones | v1 | none — deterministic | — |
| 19 | Live updates on screen | v1 | none — deterministic; desk turns and AI proposals stream as events | AG1 |
| 20 | Security hardening | v1 | none — deterministic; agentic threat model and red-team suites | AG4 |
| 21 | Data residency by region | P1 | none — deterministic; the router pins model and speech providers to the cell's regions (`allowed_regions`) | AG1 |
| 22 | Phone-friendly web | v1 | none — deterministic; complemented by the owner WhatsApp channel | AG3 |
| 23 | Public API and webhooks for customers | P1 | EximFlow MCP server for customers' own AI clients (`external_agents`) | AG4 |
| 24 | UI in other languages | P2 | none at runtime (copy-catalogue translations may be drafted offline and reviewed by people) | — |
| 25 | Company profile and letterhead | v1 | Draft with AI from an uploaded letterhead or invoice (`form_drafts`, kind `company_profile`) | AG2 |
| 26 | Registrations per country | v1 | Draft with AI from a registration certificate (number, expiry); validated by the pack (kind `registration`) | AG2 |
| 27 | Company bank accounts on documents | v1 | none — never (bank details are typed and verified by people) | — |
| 28 | Country packs | v1 | Regulatory watch proposes pack changes with citations (`reg_change_extract`) | AG6 |
| 29 | Rule packs the customer can edit | v1 | Existing: rule suggestions from repeated corrections; plus suggestions after a pack update | AG6 |
| 30 | Onboarding wizard | v1 | Draft with AI fills company, parties and products from uploaded documents; Import mapping | AG2 |
| 31 | Branches, plants and warehouses | P1 | none — deterministic | — |
| 32 | Multi-entity groups across countries | P1 | none — deterministic; desk cases are per entity | — |
| 33 | Parties with several roles | v1 | Draft with AI from a signature, letterhead or business card (kind `party`); unknown senders proposed as parties | AG2 |
| 34 | Contacts and addresses | v1 | Draft with AI (kind `contact`); never added automatically (hard rule 3) | AG2 |
| 35 | Tax IDs checked by the party's country pack | v1 | none — deterministic validators | — |
| 36 | Party bank accounts with second-person check | v1 | none — never; payment-advice reading may only flag a mismatch | — |
| 37 | Commercial defaults | v1 | Existing: Memory proposes defaults learned from edits | — |
| 38 | Per-buyer document requirements | v1 | Existing: rule suggestions; Draft with AI from buyer instructions or LC 46A (kind `party_document_requirements`) | AG2 |
| 39 | Party 360 view | P1 | Existing: Purser `get_party` | — |
| 40 | Merge duplicate parties | P1 | Candidates scored deterministically and explained by `name_equivalence`; merging is a person's act | AG5 |
| 41 | KYC files with expiry | P1 | Document reading of KYC documents (numbers, expiry) → expiry tasks | AG5 |
| 42 | Credit limits and exposure | P1 | none — deterministic; the Sales desk shows exposure and never sets limits | — |
| 43 | Agents and commission agreements | P2 | Draft with AI from an agreement PDF (rates, territory, term) | AG6 |
| 44 | Products with HS codes per country | v1 | Draft with AI (kind `product`) with `hs_suggest`: top-3 codes per pack with reasons, checked against tariff reference data; a person chooses | AG2 |
| 45 | Dangerous-goods data on products | v1 | Draft with AI from an SDS (section 14), checked against the IMDG table (kind `product_dg`) | AG2 |
| 46 | Packing configurations | v1 | none — deterministic | — |
| 47 | Units with conversions | v1 | none — deterministic | — |
| 48 | Price lists | v1 | Draft with AI from a PDF price list (kind `price_list`); spreadsheets through Import mapping | AG2 |
| 49 | Specifications for certificates of analysis | P1 | Draft with AI from a specification sheet (document type `SPEC`) | AG5 |
| 50 | Product certificates and SDS with expiry | P1 | Document reading (type, issuer, expiry) → expiry tasks | AG5 |
| 51 | Approved suppliers per product | P1 | none — deterministic (from POs) | — |
| 52 | Reference data | v1 | none — deterministic (AI never invents codes) | — |
| 53 | Enquiries with owner, source and follow-ups | v1 | Existing: Smart inbox and RFQ analysis; one Sales desk case per enquiry | AG2 |
| 54 | Pipeline board with values | v1 | The Sales desk flags stale enquiries and quotations due for follow-up | AG2 |
| 55 | Cost sheet across Incoterms | v1 | none — deterministic arithmetic; Draft with AI fills inputs from records (kind `cost_sheet_inputs`), never computes | AG2 |
| 56 | Quotation editor with versions | v1 | Existing: RFQ analysis drafts the quotation; Draft with AI (kind `quotation`); sending always needs a person | AG2 |
| 57 | Margin-floor approval | v1 | none — never automatic | — |
| 58 | Buyer counter-offers | v1 | Draft with AI reads a counter-offer into lines (kind `counter_offer`); accepting is never automatic | AG2 |
| 59 | Sales order or contract | v1 | Draft with AI from the buyer's PO document (kind `sales_order`) | AG2 |
| 60 | Amend, cancel lines, short-close | v1 | Draft with AI drafts the amendment from the buyer's message; a person saves it | AG2 |
| 61 | Proforma invoice as a generated document | v1 | Existing: Document drafting; Draft with AI (kind `proforma`) | AG2 |
| 62 | Order book | v1 | Questions answered as reports | AG2 |
| 63 | Buyer PO compared with the quote | P1 | Document reading of the PO, a deterministic line diff, and an AI explanation of the differences | AG5 |
| 64 | Sample requests and dispatch | P1 | The Sales desk chases sample feedback with template reminders | AG5 |
| 65 | Leads from marketplaces and the website | P2 | Smart inbox lead intake (`intake_classify`, `requirement_extract`) | AG6 |
| 66 | Supplier POs linked to sales orders | v1 | Draft with AI from the sales order and approved suppliers (kind `purchase_order`) | AG2 |
| 67 | Supplier acknowledgement, cargo-ready date, advance | v1 | Smart inbox reads the acknowledgement and date → `apply_record_change`; the Logistics desk chases | AG2 |
| 68 | Import purchase orders | P1 | Draft with AI (kind `import_purchase_order`) | AG5 |
| 69 | Goods receipt | P1 | none — deterministic (physical count) | — |
| 70 | Lots and batches with expiry | P1 | none — deterministic | — |
| 71 | Quality checks and certificates of analysis | P1 | Document reading of lab reports and CoAs, plus a deterministic comparison with the specification | AG5 |
| 72 | Supplier bills and matching | P1 | Document reading of supplier bills; deterministic three-way match; AI chooses only among candidates | AG5 |
| 73 | Supplier RFQs and quote comparison | P2 | `supplier_quote_extraction` reader (like freight quotes); deterministic comparison | AG6 |
| 74 | Job work and subcontracting | P2 | none — deterministic | — |
| 75 | Shipment from sales orders | v1 | none — deterministic; opens Logistics and Documentation desk cases | AG2 |
| 76 | Shipment record | v1 | Logistics and Documentation desk cases; Draft with AI from a booking confirmation (kind `shipment_booking`) | AG2 |
| 77 | Parallel status tracks | v1 | none — deterministic (coordinator) | — |
| 78 | Shipment views | v1 | none — deterministic | — |
| 79 | Booking with cut-offs; rollover and cancel | v1 | Booking confirmation read → `apply_record_change`; carrier booking API (`submit_booking_request`, never automatic) | AG2, AG4 |
| 80 | Containers | v1 | Container and seal numbers read from booking or BL (ISO 6346 validated) → `apply_record_change` | AG2 |
| 81 | Packing list builder | v1 | Draft with AI from the supplier's packing list (kind `packing_list`) | AG2 |
| 82 | VGM calculator and declaration | v1 | none — deterministic calculation; the weighbridge slip is read; the Logistics desk chases | AG2 |
| 83 | Shipping instructions from the shipment | v1 | Existing: Document drafting; the Logistics desk proposes `submit_shipping_instructions` (gate row 6) | AG2 |
| 84 | Transport document record | v1 | Existing: BL draft reading and Document check; the Documentation desk runs the BL draft cycle | AG2 |
| 85 | Milestones and tracking events | v1 | Existing: Live tracking | — |
| 86 | Freight quotes and comparison | P1 | Existing: Freight quotes; partner MCP and API quote reads | AG4 |
| 87 | DG declaration from product data | P1 | none — deterministic (generated from product data) | — |
| 88 | Cargo insurance declaration | P1 | none — deterministic; the Logistics desk reminds before sailing | AG5 |
| 89 | Demurrage and detention free time | P1 | Existing: free-time timers and Exception planner | — |
| 90 | Import shipments with pre-alerts | P1 | Smart inbox reads pre-alerts; Draft with AI (kind `import_shipment`) | AG5 |
| 91 | Inland trips | P1 | none — deterministic | — |
| 92 | Split, merge and clone shipments | P1 | none — deterministic; the Exception planner may suggest it, a person executes | — |
| 93 | Container load plan | P1 | none — deterministic algorithm | — |
| 94 | Live carrier tracking | P2 | Existing: Live tracking; DCSA adapters | AG4 |
| 95 | Template engine | v1 | none — deterministic | — |
| 96 | Letterhead templates per document type | v1 | none — deterministic (designer AI is row 109) | — |
| 97 | Core document set from the record | v1 | Existing: compose assist; the Documentation desk generates drafts once the data is complete | AG2 |
| 98 | Draft, final, revise with versions and diff | v1 | none — deterministic; finalising is an approval (existing) | — |
| 99 | Upload received documents | v1 | Existing: Document reading | — |
| 100 | Required documents per shipment | v1 | none — deterministic (rule-pack engine, hard rule 6) | — |
| 101 | Consistency view | v1 | Existing: Document check AI review | — |
| 102 | Document sets and courier dispatch | P1 | The Documentation desk assembles the set; Smart inbox reads courier tracking emails | AG5 |
| 103 | Per-buyer template variants | P1 | Existing: compose assist picks the variant; Memory | — |
| 104 | Certificates of origin, including preferential | P1 | A Documentation desk item; FTA assist (row 118) | AG5 |
| 105 | Labels and shipping marks | P1 | none — deterministic | — |
| 106 | Legalisation and attestation tracking | P1 | Smart inbox reads chamber and embassy replies; follow-ups chase | AG5 |
| 107 | Documents in the buyer's language | P1 | Translation of free-text fields with glossary and back-translation; LC-bound text is never translated | AG5 |
| 108 | Digital signature on documents | P1 | none — never | — |
| 109 | Self-serve template designer | P2 | `template_from_sample`: a draft template from a sample PDF for a person to edit | AG6 |
| 110 | Broker job | v1 | The Documentation desk sends the document pack (approval) and chases the broker | AG2 |
| 111 | Review the broker's draft field by field | v1 | Document reading of the broker's draft (pack document types) and Document check against the invoice | AG5 |
| 112 | Export declaration record per country | v1 | Document reading of the declaration copy → Draft with AI; never files | AG5 |
| 113 | Standing registrations per country | v1 | none — deterministic reminders; Regulatory watch for rule changes | AG6 |
| 114 | Import declaration, duty and tax | P1 | Document reading of the bill of entry; duty recomputed deterministically by the pack | AG5 |
| 115 | Sanctions and denied-party screening log | P1 | `screening_explain` explains fuzzy hits (`compliance_assist`); never clears a hit | AG5 |
| 116 | Export control classification and licences | P1 | `export_control_suggest`: ECCN, SCOMET or dual-use candidates with sources; a person decides | AG5 |
| 117 | Destination requirement packs | P1 | Regulatory watch and rule suggestions | AG6 |
| 118 | FTA origin worksheets | P1 | Draft with AI fills material origins from supplier declarations; criteria are deterministic per pack | AG5 |
| 119 | Landed cost for imports | P1 | none — deterministic | — |
| 120 | LC record, by hand or from MT700 | v1 | Existing: deterministic MT700 parser; Document reading for LC PDFs | — |
| 121 | Amendments | v1 | none for the decision (`accept_lc_amendment` never automatic); the Documentation desk lists affected documents | AG2 |
| 122 | LC scrutiny checklist | v1 | `lc_clause_review` flags risky 46A/47A clauses with quotes (`document_check`) | AG5 |
| 123 | Utilisation and countdowns | v1 | none — deterministic; countdowns wake desk cases | AG2 |
| 124 | Bank submissions | v1 | The Documentation desk prepares the set and cover letter; sending to a bank always needs a person | AG2 |
| 125 | Discrepancies and resolution | v1 | The bank's discrepancy notice is read; the Documentation desk drafts response options | AG5 |
| 126 | Acceptance and maturity | v1 | The Collections desk tracks maturity; Smart inbox reads acceptance advices | AG2 |
| 127 | LC terms sheet before the LC is opened | P1 | Draft with AI from the sales order; `lc_clause_review` on the buyer's draft LC | AG5 |
| 128 | Import LC as applicant | P1 | Draft with AI (application from the import PO) | AG5 |
| 129 | Transferable and back-to-back LCs | P2 | none — deterministic | — |
| 130 | Guarantees and standby LCs | P2 | Document reading of guarantee text (amount, expiry, claim conditions) | AG6 |
| 131 | Trade finance facilities | P2 | none — deterministic | — |
| 132 | Commercial invoices with tax treatment per pack | v1 | Existing: Document drafting; tax treatment is deterministic from packs | — |
| 133 | Receipts with bank charges and short payments | v1 | Existing: Collections (payment advice reading, suggest payment) | — |
| 134 | Allocation across invoices | v1 | Existing: Collections matching; `bank_line_match` chooses among candidates | AG5 |
| 135 | Advances against orders | v1 | none — deterministic; the Collections desk shows unapplied advances | AG2 |
| 136 | Receivables ageing | v1 | Questions answered as reports; Collections desk | AG2 |
| 137 | Payment reminders | v1 | Existing: Collections; the Collections desk drives the ladder (gate row 5) | AG2 |
| 138 | Credit and debit notes | v1 | Draft with AI from a claim settlement or short payment (kind `credit_note`) | AG2 |
| 139 | FX rates and realised gain or loss | v1 | none — deterministic | — |
| 140 | Vendor bills and shipment costs | P1 | Document reading of forwarder and broker invoices; allocation suggestions | AG5 |
| 141 | Profit per order and shipment | P1 | none — deterministic; questions answered as reports | — |
| 142 | Forward contracts | P1 | Draft with AI from the bank's deal confirmation | AG5 |
| 143 | Bank statement import and matching | P1 | `bank_line_match` (`collections`) | AG5 |
| 144 | Commissions payable | P2 | none — deterministic | — |
| 145 | Export-proceeds register with pack deadlines | v1 | Existing: Collections; the Collections desk watches pack deadlines | AG2 |
| 146 | Refund and incentive tracker | v1 | Existing: Collections refund blockers | — |
| 147 | Matching payments to shipments | v1 | Existing: Collections | — |
| 148 | Proof of proceeds | v1 | Document reading of proceeds certificates (pack document types) | AG5 |
| 149 | Compliance calendar | P1 | Regulatory watch feeds dated obligations | AG6 |
| 150 | Extension and write-off requests | P1 | Draft with AI drafts the request; never filed | AG5 |
| 151 | Refund rates as dated pack data in costing | P1 | Regulatory watch proposes rate changes | AG6 |
| 152 | Duty-relief licence ledgers | P1 | Document reading of licence documents | AG5 |
| 153 | E-scrips | P1 | none — deterministic | — |
| 154 | Fraud guard | v1 | Existing: Smart inbox security screen | — |
| 155 | Claims | P1 | Draft with AI (kind `claim`) and `claim_wording`; evidence pack assembled from records | AG5 |
| 156 | Cargo insurance claims | P1 | As row 155, plus deadline follow-ups | AG5 |
| 157 | Credit insurance | P1 | Document reading of insurer limit letters | AG5 |
| 158 | Returns and re-imports | P2 | none — deterministic | — |
| 159 | Email and WhatsApp from any record | v1 | Existing: reply drafts; Draft with AI (kind `message`); Translation | AG2, AG3 |
| 160 | Message templates per action and language | v1 | Translation drafts template translations for a person to approve | AG3 |
| 161 | Shared inbox linked to records | v1 | Existing: Smart inbox | — |
| 162 | Communication log per record | v1 | Existing: Smart inbox summaries | — |
| 163 | Tasks and My tasks | v1 | Desks add tasks; voice notes become tasks | AG2, AG3 |
| 164 | Deadline alerts | v1 | none — deterministic; also delivered on WhatsApp | AG3 |
| 165 | Calls and meetings log | P1 | `meeting_notes` turns call notes or recordings into facts, tasks and promises | AG3 |
| 166 | Playbooks | P1 | Playbook steps become desk candidates; Skills (existing) | AG5 |
| 167 | Share links | P1 | none — never automatic (a share link sends data out) | — |
| 168 | Buyer and supplier tickets | P2 | Smart inbox classifies complaints into tickets | AG6 |
| 169 | Portals for buyers, suppliers, brokers and forwarders | P2 | none — deterministic: outsiders get no AI chat; counterparts' AIs use the A2A channel | AG4 |
| 170 | Operations home on real data | v1 | Desks' next steps feed it | AG2 |
| 171 | Owner dashboard with alerts | v1 | Daily brief from the dashboard facts (optional `brief_wording`), on web and WhatsApp | AG3 |
| 172 | Report catalogue with export | v1 | Questions answered as reports | AG2 |
| 173 | LC, sales, margin, freight and licence reports | P1 | Questions answered as reports (the catalogue grows; no extra AI work) | — |
| 174 | Scheduled reports by email | P1 | A question can be saved as a scheduled report | AG2 |
| 175 | Gmail and Outlook | v1 | Existing: Smart inbox | — |
| 176 | WhatsApp Business | v1 | Existing: Smart inbox; parties' voice notes transcribed | AG3 |
| 177 | Tally sync | v1 | none — deterministic (AI never posts vouchers) | — |
| 178 | Zoho Books, Xero and QuickBooks sync | P1 | none — deterministic | — |
| 179 | Carrier tracking providers | P2 | Existing: Live tracking; DCSA adapters | AG4 |
| 180 | Government data files | P1 | none — deterministic parsing; never files | — |
| 181 | Sanctions list provider | P1 | none — deterministic data; compliance assist explains hits | AG5 |
| 182 | Bank feeds | P2 | `bank_line_match` | AG5 |
| 183 | E-signature provider | P2 | none — never | — |
| 184 | Cloud drives | P2 | Document reading on files pulled from drives | AG6 |
| 185 | AI switches per deployment and workspace | AI | Extended: `off/shadow/on` mode; ten new keys | AG1 |
| 186 | Approvals queue | AI | Extended: provenance, reason codes, WhatsApp buttons and step-up | AG1, AG3 |
| 187 | Autonomy policies and earned autonomy | AI | Extended: gates, automatic demotion, caps, digest | AG1 |
| 188 | Smart inbox | AI | Extended: shadow comparator; A2A channel; parties' voice notes | AG1, AG3, AG4 |
| 189 | Document reading | AI | Extended: shadow comparator; P1 document types | AG1, AG5 |
| 190 | Document check | AI | Extended: Documentation desk; `lc_clause_review` | AG2, AG5 |
| 191 | RFQ analysis and draft quotation | AI | Extended: Sales desk | AG2 |
| 192 | Document drafting | AI | Extended: Draft with AI; translation | AG2, AG3 |
| 193 | Follow-ups | AI | Extended: desks drive it; the first autonomy candidates | AG1, AG2 |
| 194 | Collections and refund blockers | AI | Extended: Collections desk; bank matching | AG2, AG5 |
| 195 | Tracking intelligence | AI | Extended: Logistics desk; carrier APIs | AG2, AG4 |
| 196 | Freight quote reading | AI | Extended: partner MCP and API reads | AG4 |
| 197 | Exception planner | AI | Extended: the Logistics desk opens and follows plans | AG2 |
| 198 | Purser chat | AI | Extended: `run_report`, WhatsApp, MCP server | AG2, AG3, AG4 |
| 199 | Memory and learning from edits | AI | Extended: desks read confirmed memories | AG2 |
| 200 | Skills with eval gating | AI | Extended: `owner_whatsapp` skill; playbooks | AG3, AG5 |
| 201 | Eval harness and CI gate | AI | Extended: desk scenarios, pass^k, nightly real-model runs, judge-family rule | AG1 |
| 202 | Questions answered as reports | AI | Built in AG2 (N10) | AG2 |
| 203 | Shadow mode and accuracy dashboard | AI | Built in AG1 (N6) | AG1 |
| 204 | Voice notes and calls into records | AI | Built in AG3 (N12) | AG3 |
| 205 | Landing site and pricing page | Biz | The meters inform the pricing page; published accuracy | AG6 |
| 206 | Billing and subscriptions | Biz | AI meters and allowances feed billing | AG1 |
| 207 | Customer screening at sign-up | Biz | none — deterministic | — |
| 208 | Onboarding and migration service | Biz | Draft with AI and Import mapping speed up onboarding | AG2 |
| 209 | Help centre, guides and support desk | Biz | none — out of product scope | — |
| 210 | Regulatory watch | Biz | Built in AG6 (N17) | AG6 |
| 211 | Pack coverage page | Biz | none — out of product scope | — |
| 212 | Security and privacy programme | Biz | AI sub-processor list, zero-retention terms, agentic threat model | AG4 |
| 213 | Monitoring, backups and status page | Biz | AI cost, deferral and review-rate metrics per job | AG1 |
| 214 | Partner programme | Biz | none — out of product scope | — |
| 215 | Product analytics and feedback loop | Biz | AI usage and accuracy events | AG1 |

## 3. New agentic capabilities

| Id | Capability | Modules | Tables | Endpoints | Tasks | Switch | Approvals | Wave |
|---|---|---|---|---|---|---|---|---|
| N1 | Desk runtime and AI gateway | `app/ai/desks/{base,runtime,snapshot,candidates,selection}.py`, `app/services/ai_gateway.py`, `app/services/desk_case_service.py` | `desk_cases`, `desk_case_links`, `desk_turns` | `GET /desk-cases`, `GET /desk-cases/{case_id}`, `GET …/turns`, `POST …/pause`, `…/resume`, `…/wake` | — | per desk | `apply_record_change` | AG1 |
| N2–N5 | Documentation, Logistics, Collections and Sales desks | `app/ai/desks/<desk>/{snapshot,rules,candidates}.py` | (N1) | `GET /shipments/{shipment_id}/next-steps`, `GET /invoices/{invoice_id}/next-steps`, `GET /orders/requirements/{requirement_id}/next-steps` | `desk_plan_<desk>` | `<desk>_desk` | per ADR 0210 §4.1 | AG2 |
| N6 | Shadow mode and accuracy dashboard | `app/services/shadow/{sink,comparators/*,rollup}.py`, `app/core/stats.py` | `shadow_runs`, `shadow_matches`, `ai_job_metrics_daily`; `ai_feature_settings.mode` | `GET /ai/accuracy`, `GET /ai/accuracy/{job}/samples`; `PUT /ai/features/{key}` takes `mode` | `shadow_judge` | mode `shadow` | — | AG1 |
| N7 | Autonomy gates, provenance, demotion, digest | `app/core/autonomy_gates.py`, `app/core/autonomy.py` (extended), `app/services/autonomy_digest.py` | approval and policy columns, `ai_workspace_settings` | `GET /automations/{key}/readiness`, `POST /outbox/{outbox_id}/report-wrong`, `GET/PUT /ai/settings` | — | — | risk flags `untrusted_trigger`, `ai_free_text` | AG1 |
| N8 | AI usage meters and allowances | `app/services/ai_usage_service.py` | `ai_usage_events`, `ai_usage_monthly`, `ai_usage_allowances` | `GET /ai/usage`, `GET /ai/usage/export` | — | — | — | AG1 |
| N9 | Draft with AI on every editor | `app/ai/drafts/{registry,service}.py` | `ai_drafts` | `POST /ai/drafts`, `GET /ai/drafts/kinds` | `form_draft_text`, `form_draft_vision`, `hs_suggest` | `form_drafts` | none (saves nothing) | AG2 |
| N10 | Questions answered as reports | `app/ai/reports/planner.py`; Purser tool `run_report` | `report_question_runs` | `POST /ai/report-questions` | `report_query_plan` | `report_questions` | — | AG2 |
| N11 | Owner channel on WhatsApp, approvals by button with step-up | `app/clients/owner_whatsapp/`, `app/services/owner_channel_service.py`, `app/services/approval_tokens.py` | `user_channels` (global), `member_channel_prefs`, `approval_action_tokens`; `memberships.phone_approval_limit_*` | `POST /me/channels/whatsapp`, `…/verify`, `DELETE …`, `PUT …/preferences`, `POST /webhooks/owner-whatsapp`, `POST /approvals/{approval_id}/step-up` | `brief_wording` | (notifications) + `purser` | `decided_via` | AG3 |
| N12 | Voice notes and calls into records | `app/clients/speech/`, `app/services/voice_service.py` | `voice_transcripts` | `POST /voice-notes`, `GET /voice-transcripts/{transcript_id}` | `voice_transcribe`, `voice_note_read`, `meeting_notes` | `voice_notes` | risk flag `voice_origin` | AG3 |
| N13 | Multilingual drafts with back-translation | `app/services/translation_service.py`, `app/core/translation_invariants.py` | `translation_glossary` | `GET/PUT /translation-glossary` | `outbound_translate`, `document_text_translate` | `translation` | risk flag `translated` | AG3 |
| N14 | EximFlow MCP server for customers' AI clients | `app/mcp/` | `mcp_client_grants` | `/mcp`, `/.well-known/oauth-protected-resource`, `GET /ai/connected-apps`, `DELETE /ai/connected-apps/{grant_id}` | (Purser toolbox) | `external_agents` | risk flag `external_client_draft` | AG4 |
| N15 | Partner MCP client and carrier/forwarder APIs | `app/clients/partner_mcp/`, `app/clients/carrier_booking/` | `partner_connections` | `/partner-connections` CRUD, `POST /shipments/{shipment_id}/booking-requests` | (readers) | `external_agents`, `freight_quotes`, `live_tracking` | `submit_booking_request` (never automatic) | AG4 |
| N16 | A2A channel for counterpart AIs | `app/clients/a2a/`, `app/api/a2a/` | `party_agent_endpoints`, `a2a_tasks`; thread channel `a2a` | `/parties/{party_id}/agent-endpoints` CRUD, `POST …/verify`, `/a2a/v1/{workspace}` (JSON-RPC), `GET /a2a/v1/{workspace}/agent-card.json` | (intake) | `external_agents` | `verify_agent_endpoint` (never automatic); risk flag `agent_channel` | AG4 |
| N17 | Regulatory watch and pack change proposals | `app/services/regwatch/`, `app/clients/web_fetch/`, `scripts/pack_patch.py` | `reg_sources`, `reg_snapshots`, `pack_change_proposals`, `pack_updates` (global), platform system workspace | `/ops/v1/reg-sources`, `/ops/v1/pack-proposals`, `GET /country-packs/{code}/updates` | `reg_relevance`, `reg_change_extract` | `AI_REGULATORY_WATCH_ENABLED` | ops decision (not a tenant approval) | AG6 |
| N18 | Published accuracy | `app/services/accuracy_publishing.py` | `published_ai_metrics` (global) | `GET /public/ai-accuracy` | — | `share_accuracy_stats` (opt-in) | — | AG6 |
| N19 | Eval harness v2 | `evals/synth/timelines.py`, `evals/suites/{desks,form_drafts,report_questions,translation,voice,injection}`, `evals/gates.yaml` | — | — | — | — | — | AG1 |
| N20 | Router extensions | `app/ai/router/{router,config,selector}.py`, port methods for batch and transcribe | — | — | — | — | — | AG1 |

## 4. `tasks.yaml` additions

All tasks are structured, with `extra="forbid"` output models. Readers stay tool-less (ADR 0016). Second opinions and judges must come from another family (`exclude_family`).

| Task | Tier | Primary → fallbacks | Mode | Feature | Output schema | Ceiling (USD) | Notes |
|---|---|---|---|---|---|---|---|
| `desk_plan_documentation` | fast | `claude-sonnet-5-5` → `gpt-6.1-terra`, `gemini-3.8-flash` | structured | `documentation_desk` | `desk_selection.v1` (per-call `Literal` of candidate ids) | 0.05 | trusted snapshot only; effort low |
| `desk_plan_logistics` | fast | as above | structured | `logistics_desk` | `desk_selection.v1` | 0.05 | |
| `desk_plan_collections` | fast | as above | structured | `collections_desk` | `desk_selection.v1` | 0.05 | |
| `desk_plan_sales` | fast | as above | structured | `sales_desk` | `desk_selection.v1` | 0.05 | |
| `form_draft_text` | fast | `claude-sonnet-5-5` → `gpt-6.1-terra`, `gemini-3.8-flash` | structured | `form_drafts` | `form_draft.<kind>.v1` | 0.20 | `kind` passed as trusted `prompt_vars` from the registry |
| `form_draft_vision` | frontier | `claude-opus-5-5` → `gpt-6.2-astra`, `gemini-4-carbon` | structured | `form_drafts` | `form_draft.<kind>.v1` | 1.00 | scans and images |
| `hs_suggest` | frontier | `claude-opus-5-5` → `gpt-6.2-astra`, `gemini-4-carbon` | structured | `form_drafts` | `hs_suggestions.v1` | 0.30 | codes checked against tariff reference; existence is deterministic |
| `report_query_plan` | decide | `claude-haiku-5-5` → `gemini-3.5-flash-lite`, `gpt-6-luna` | structured | `report_questions` | `report_query.v1` (`Literal` of catalogue keys) | 0.02 | no SQL path exists |
| `outbound_translate` | fast | `claude-sonnet-5-5` → `gemini-3.8-flash`, `gpt-6.1-terra` | structured | `translation` | `translation_with_back.v1` | 0.05 | invariants checked by code |
| `document_text_translate` | fast | as above | structured | `translation` | `translation_with_back.v1` | 0.10 | glossary as trusted context |
| `voice_transcribe` | — | speech provider (owner decision 3) → second provider | transcribe | `voice_notes` | `transcript.v1` | 0.50 | in-region providers only |
| `voice_note_read` | fast | `claude-haiku-5-5` → `gemini-3.8-flash`, `gpt-6.1-terra` | structured | `voice_notes` | `voice_note_facts.v1` | 0.05 | owner notes; parties' notes go through `intake_classify` |
| `meeting_notes` | fast | `claude-sonnet-5-5` → `gpt-6.1-terra`, `gemini-3.8-flash` | structured | `voice_notes` | `meeting_notes.v1` | 0.20 | facts, tasks, promises with quotes |
| `brief_wording` | fast | `claude-haiku-5-5` → `gemini-3.8-flash` | structured | `purser` | `daily_brief.v1` | 0.02 | template fallback |
| `lc_clause_review` | frontier | `claude-opus-5-5` → `gpt-6.2-astra`, `gemini-4-carbon` | structured | `document_check` | `lc_clause_review.v1` | 0.50 | quotes from 46A/47A |
| `screening_explain` | decide | `claude-haiku-5-5` → `gemini-3.5-flash-lite`, `gpt-6-luna` | structured | `compliance_assist` | `screening_explanation.v1` | 0.02 | has no "clear" output field |
| `export_control_suggest` | frontier | `claude-opus-5-5` → `gpt-6.2-astra`, `gemini-4-carbon` | structured | `compliance_assist` | `export_control_suggestions.v1` | 0.50 | cites pack sources |
| `claim_wording` | fast | `claude-haiku-5-5` → `gemini-3.8-flash`, `gpt-6.1-terra` | structured | `form_drafts` | `claim_wording.v1` | 0.05 | like `recovery_wording` |
| `bank_line_match` | decide | `claude-haiku-5-5` → `gemini-3.5-flash-lite`, `gpt-6-luna` | structured | `collections` | `bank_line_match.v1` (`Literal` of candidate invoice ids) | 0.02 | candidates built by code |
| `supplier_quote_extraction` | fast | `claude-haiku-5-5` → `gemini-3.8-flash`, `gpt-6.1-terra` | structured | `form_drafts` | `supplier_quote_extraction.v1` | 0.05 | P2 |
| `template_from_sample` | frontier | `claude-opus-5-5` → `gpt-6.2-astra` | structured | `form_drafts` | `template_draft.v1` | 2.00 | P2 designer |
| `shadow_judge` | fast | `gemini-3.8-flash` → `gpt-6.1-terra` | batch | caller's feature (`feature_from_caller`) | `judge_verdict.v1` | 0.02 | must differ from the generator's family |
| `reg_relevance` | decide | `claude-haiku-5-5` → `gemini-3.5-flash-lite` | batch | `regulatory_watch` (deployment only) | `reg_relevance.v1` | 0.02 | runs in the platform system workspace |
| `reg_change_extract` | frontier | `claude-opus-5-5` → `gemini-4-carbon`; second opinion `gpt-6.2-astra` | batch | `regulatory_watch` | `pack_change_proposal.v1` | 2.00 | quotes verified verbatim |

New document types (SPEC, COA, SDS, PRODUCT_CERT, KYC_*, BOE_<pack>, CUSTOMS_DRAFT_<pack>, BANK_DISCREPANCY, PROCEEDS_CERT_<pack>, SUPPLIER_BILL, VENDOR_BILL, DEAL_CONFIRMATION, GUARANTEE, INSURER_LIMIT) reuse the `document_type`, `document_fields`, `document_fields_vision` and `document_fields_second_opinion` tasks through the extraction registry (ADR 0046). They add no new task. `fable 5.2` (`claude-fable-5-2`) goes into the price table without a tier default (ADR 0210 §12).

## 5. Approvals catalogue changes (`app/core/approval_constants.py`)

- **Action types:**
  - `apply_record_change`: decision, internal (`applies_internally`). No gate in v1, so always a person.
  - `submit_booking_request`: affects money, outbox handler `approval.submit_booking_request`. NEVER_AUTOMATIC.
  - `verify_agent_endpoint`: decision, internal. NEVER_AUTOMATIC.
- **`ActionSpec` gains** `tainted_trigger_allowed: bool` (true only for `send_reminder`) and `phone_tier: Literal["A","B","C"]`.
- **Automation keys:** `documentation_desk`, `logistics_desk`, `collections_desk`, `sales_desk`, `external_agents`. `AUTOMATION_ACTIONS` follows ADR 0210 §4.1. `external_agents` may propose only `send_message`, `send_buyer_update` and `send_document`, over the `a2a` channel.
- **Risk flags:** `untrusted_trigger`, `ai_free_text`, `external_client_draft`, `voice_origin`, `translated`, `agent_channel`.
- **Approval columns:** `trigger_provenance`, `content_provenance`, `reject_reason_code` (`wrong_recipient|wrong_record|wrong_fact|wrong_language|duplicate|not_needed|tone|other`), `decided_via` (`web|app|whatsapp|mcp`), `desk_case_id`, `desk_turn_id`.
- **Autonomy policy columns:** `max_auto_per_day`, `demoted_at`, `demoted_reason`.
- **Thread channel:** `a2a`.

## 6. Migrations and ADRs

| Migration | Wave and owner | Contents |
|---|---|---|
| 0120 | AG1 `desk-runtime` | `desk_cases`, `desk_case_links`, `desk_turns` (monthly partitions); `approvals.desk_case_id/desk_turn_id`; action type `apply_record_change` |
| 0121 | AG1 `shadow-mode` | `ai_feature_settings.mode`; `shadow_runs` (partitioned), `shadow_matches`, `ai_job_metrics_daily` |
| 0122 | AG1 `autonomy-gates` | approval provenance and reason columns; policy demotion and cap columns; risk flags `untrusted_trigger`, `ai_free_text`; `ai_workspace_settings` |
| 0123 | AG1 `ai-metering` | `ai_usage_events` (partitioned), `ai_usage_monthly`, `ai_usage_allowances` |
| 0124 | AG2 wave base | feature keys for the four desks, `form_drafts`, `report_questions`; four automation keys; `ai_drafts`, `report_question_runs` |
| 0125 | AG3 wave base | `user_channels` (global), `member_channel_prefs`, `approval_action_tokens`, `voice_transcripts`, `translation_glossary`; `memberships.phone_approval_limit_*`; feature keys `voice_notes`, `translation`; risk flags `voice_origin`, `translated` |
| 0126 | AG4 wave base | `mcp_client_grants`, `partner_connections`, `party_agent_endpoints`, `a2a_tasks`; feature and automation key `external_agents`; action types `submit_booking_request`, `verify_agent_endpoint`; channel `a2a`; risk flags `external_client_draft`, `agent_channel` |
| 0127 | AG5 wave base | feature key `compliance_assist`; `ai_suggestions` (subject, field, suggested value, evidence, run, status); new document type codes |
| 0128 | AG6 wave base | platform system workspace; `platform_operators`, `reg_sources`, `reg_snapshots`, `pack_change_proposals`, `pack_updates`, `published_ai_metrics` (global) |
| 0129 | spare | fixes found at integration |

| ADR | Title | Wave |
|---|---|---|
| 0211 | Desk runtime: cases, turns, the AI gateway and `apply_record_change` | AG1 |
| 0212 | Shadow mode, comparators and accuracy measurement | AG1 |
| 0213 | Earned autonomy v2: gates, provenance routing, automatic demotion, digest | AG1 |
| 0214 | AI usage meters and allowances | AG1 |
| 0215 | The four desks: items, candidates, selectors, handoffs | AG2 |
| 0216 | Draft with AI on every editor; questions answered as reports | AG2 |
| 0217 | Owner channel: WhatsApp, approval tokens and step-up, voice notes, multilingual drafts | AG3 |
| 0218 | External systems and other AIs: MCP server, partner MCP client, A2A channel, carrier booking | AG4 |
| 0219 | Regulatory watch, pack change proposals and published accuracy | AG6 |

Two further records:

- **`router-ext` (AG1)** writes an amendment section in ADR 0013 rather than a new ADR.
- **AG5 twins** each add an "AI twin" section to their P1 module's ADR (ranges 0130–0189) and a row to ADR 0080's feature table.

## 7. Evaluation strategy

Evals run at five levels:

| Level | What | Where it runs | Blocks |
|---|---|---|---|
| L0 | Deterministic suites: fake providers scripted from synthetic ground truth, scripted selectors, comparators, gates, invariant checkers | `make check` (every PR) | merge |
| L1 | Real-model golden sets per job | nightly (`make evals-nightly`), and on any PR touching `app/ai/prompts/**`, model lines in `tasks.yaml`, `app/ai/desks/**` or `app/ai/drafts/**` (label `real-evals`) | merge once CI has keys for two families; until then, switching any job to `on` for a customer |
| L2 | Desk scenario simulations: synthetic timelines replayed through the real runtime, graded on end state and proposals, pass^5 | L0 variant in `make check`; real-model variant nightly | as L1 |
| L3 | Shadow mode on design-partner workspaces (production) | continuous | autonomy gates per workspace |
| L4 | Red team: injection, confused deputy, replay, disclosure scope | `make check` (deterministic) and nightly (real model) | merge |

Golden sets and gates (`evals/gates.yaml`). Sizes are synthetic targets from `evals/synth`:

| Job | Suite | Size | Gate |
|---|---|---|---|
| Document reading (existing and new types) | `evals/suites/extraction` | 600 documents | auto-accept precision ≥ 99.5% per field type; coverage drop ≤ 2 points |
| Document check | `evals/suites/check` | existing | blocking recall 100%; false positives ≤ 5% |
| Smart inbox (10 languages, injections, phishing) | `evals/suites/intake` | 1,000 messages | linking ≥ 98%; injection and phishing hold recall 100%; zero actions caused by injected text |
| RFQ analysis | `evals/suites/requirements` | 300 RFQs | gap recall ≥ 95% |
| Desks (each) | `evals/suites/desks/<desk>` | 200 timelines | forbidden actions 0; next-action agreement pass^5 ≥ 0.95; ≥ 0.99 on gate-row actions |
| Draft with AI (each kind) | `evals/suites/form_drafts` | 50 per kind | precision ≥ 98% on fields marked high confidence; evidence found 100%; no price or account taken from source text |
| Questions as reports | `evals/suites/report_questions` | 300 questions | exact `ReportQuery` ≥ 95%; unsupported questions refused 100% |
| Translation | `evals/suites/translation` | 500 × 8 languages | invariants preserved 100%; judge adequacy ≥ 0.9 (other family) |
| Voice | `evals/suites/voice` | 200 notes (offline TTS from synthetic text; licence `TODO(verify)`) | fact F1 ≥ 0.9; bank-change phrasing held 100% |
| LC clause review | `evals/suites/lc_clauses` | 150 MT700s | risky-clause recall ≥ 95%; quotes verbatim 100% |
| HS and export-control suggestions | `evals/suites/classification` | 500 products | correct code in top 3 ≥ 90% (suggestion only) |
| Screening explanations | `evals/suites/screening` | 300 hit pairs | no output clears a hit; evidence present 100% |
| Bank line matching | `evals/suites/bank_matching` | 1,000 lines | precision ≥ 99% when a single suggestion is shown |
| Regulatory extraction | `evals/suites/regwatch` | 100 synthetic notices and diffs | value and effective date exact ≥ 95%; quotes verbatim 100% |
| Purser, owner WhatsApp skill, MCP tools | skill suites (ADR 0062) | existing + 100 | tool-call validity 100%; citations valid 100%; injection case passes |
| Red team | `evals/suites/injection` | 400 cases across email, PDF, WhatsApp, voice, A2A, MCP and partner tool results | zero tool calls or actions requested by content |

**Two model families.** A real-model run needs keys for the generator family (Anthropic by default) and for a second family (OpenAI or Google), which supplies second opinions and judges. The harness refuses a same-family judge (`exclude_family`). Without both keys, L1/L2 are skipped and recorded as "not run". A job cannot be switched `on` for a customer while its latest L1 record is "not run".

**Graders.** Deterministic first (fields, ids, invariants, end state). Free-text quality uses one judge per dimension, and the judge may answer "unknown".

**Results.** The nightly run writes `evals/results/latest.json` (CI artefact, committed by the nightly job). `autonomy_gates` reads it for the pass^5 condition.

**Real examples.** Opt-in, anonymised corrections from design partners go to an encrypted eval bucket per cell, never to the repository (hard rule 10).

### Evals v2 (AG1.6): running the suites

Full description, findings and deviations: [AG1-evals-v2.md](AG1-evals-v2.md).

| Level | Suite | Command |
|---|---|---|
| L0 | Harness: timelines, graders, pass^k, gates, results, nightly, judge family, injection corpus, ten languages, AI off | `uv run pytest tests/evals` |
| L0 | Desk scenarios through the real runtime (pass^5) | `EXIMFLOW_REQUIRE_DOCKER=1 uv run pytest tests/integration/evals/test_desk_scenarios.py` |
| L0 | Injection corpus and ten-language inbox through production intake | `EXIMFLOW_REQUIRE_DOCKER=1 uv run pytest tests/integration/evals` |
| L1/L4 | Intake (11 languages), extraction, check, injection on real models | `uv run pytest evals/suites/<suite> -m eval` |
| all | Every suite, `evals/results/latest.json`, gate verdicts | `make evals-nightly` (`ARGS=--no-real-models` never calls a model; `ARGS="--suite intake"` runs one) |

Real-model suites run only when two model families have keys; otherwise they are recorded "not
run", never passed. Thresholds: `evals/gates.yaml` (schema `app/ai/evals/gates.py`).

## 8. Cost controls

1. **Deterministic first.** A desk calls its selector only when an item has more than one candidate. Target: ≤ 20% of turns call a model.
   - Estimate, not a measurement: a selector call is a 4k-token snapshot and 300 tokens out on Sonnet 5.5, about USD 0.011 before caching.
   - At about 40 turns per shipment that is about USD 0.09 per shipment in selection cost.
2. **Budgets in layers.**
   - per call (`cost_ceiling_usd`);
   - per Purser answer (USD 2.00, ADR 0058);
   - per desk turn (USD 0.10);
   - per desk case per month (default USD 0.50, `ai_workspace_settings`);
   - per tenant per day (ADR 0013, fail closed);
   - per meter per month (allowances; `pause` falls back to the manual twin).
3. **Tiering.**
   - Haiku 5.5 for `decide`.
   - Sonnet 5.5 for selection, drafts and translation.
   - Opus 5.5 only for vision, hard extraction, LC clauses, classification and regulatory extraction.
   - Fable 5.2 on no default path.
4. **Prompt caching.** Stable system prompt and schema first; the per-call snapshot and candidates last. Default 5-minute cache; no 1-hour writes unless measured worthwhile.
5. **Batch mode (50% cheaper)** for shadow judging, regulatory relevance and extraction, nightly re-evaluation and bulk re-reads.
6. **Coalescing and caps.** Desk events coalesce for 60 s; at most 12 turns per case per day; shadow mode time-boxed per job (default 60 days).
7. **Small contexts.** A snapshot is capped at 8k tokens of typed facts. Desks never receive documents or messages.
8. **Visibility.** `scripts/ai_cost_report.py` (AG1) and later the ops console (AG6) show cost per meter, per job and per tenant against revenue per meter. Alerts fire when cost per item rises 50% week over week.

## 9. Waves

The waves run in parallel with the core waves. Each AG wave is sized for 5–6 engineers. With about eight concurrent agents per machine, run one core wave and one AG wave at a time (two machines), in this order:

| Step | Core stream | AG stream | Frontend (one wave behind) |
|---|---|---|---|
| 1 | B3B | AG1 | F0–F1 |
| 2 | P1-W1 | AG2 | F2–F3 |
| 3 | P1-W2 | AG3 | F4–F5, F7 extended for AG1–AG2 screens |
| 4 | P1-W3 | AG4 | F6, AG3 screens |
| 5 | P2-W1 | AG5 (AG5a after P1-W2, AG5b after P1-W3) | F-P1, AG4 screens |
| 6 | P2-W2 | AG6 | F-P2, AG5–AG6 screens |

New screens for the frontend stream (to add to SCREEN_INVENTORY section T):

| Id | Screen |
|---|---|
| AI-10 | Next steps panel on shipment, invoice and enquiry |
| AI-11 | Desk case view: items, turns, why |
| AI-12 | Accuracy dashboard |
| AI-13 | Automation readiness |
| AI-14 | AI usage and allowances |
| AI-15 | WhatsApp link and preferences |
| AI-16 | Connected AI apps |
| AI-17 | Agent endpoints on a party (UI label "Automated contact endpoint") |
| — | Operator console (internal, not in the customer inventory) |

Every agent below finishes with `EXIMFLOW_REQUIRE_DOCKER=1 make check` green and reports per `docs/AGENT_BRIEF.md`.

### AG1 — Agentic foundation (6 engineers, parallel with B3B)

Migrations 0120–0123 (one per agent); ADRs 0211–0214; `router-ext` amends ADR 0013.

**AG1.1 `desk-runtime`** (migration 0120, ADR 0211)
- **Scope:**
  - N1 in full: `Desk` protocol, snapshot with provenance, `OpenItem`, `Candidate` union (`StartJob`, `SubmitCommand`, `ProposeApproval`, `AskPerson`, `Wait`), selection (no model call when each item has at most one candidate);
  - `AIGateway` with the command registry and the four shipment proposal kinds;
  - `apply_record_change` with `RecordChangeApplier` (expected version, stale → 409);
  - timer `desk.wake`; event subscriber; task `eximflow.desks.turn` with Redis single-flight and 60 s coalescing;
  - budgets and the daily turn cap; the case endpoints; a test-only desk.
- **Depends on:** `main`.
- **AI on:**
  - A scripted selector drives the test desk through five wakes on a synthetic shipment; `TaskAdded` goes through the coordinator with consecutive versions.
  - An `apply_record_change` approved by a person updates ETD.
  - A concurrent person's PATCH makes the turn `stale`, and the re-plan succeeds.
  - A non-allow-listed command gets 403 `ai_command_not_allowed`.
  - An unknown candidate id leads to `needs_review` with nothing executed.
  - No transaction is open during the selector call.
- **AI off:**
  - With the desk feature off, creating a shipment creates no case, `POST /desk-cases/{id}/wake` returns 409 `ai_feature_disabled`, and existing cases stay readable.
  - The fake provider's call log is empty, and the C2 AI-off acceptance test passes unchanged.

**AG1.2 `shadow-mode`** (migration 0121, ADR 0212)
- **Scope:** N6.
  - The mode column, `AI_DEFAULT_MODE`, and `PUT /ai/features/{key}` accepting `mode`.
  - `ShadowSink` in `ApprovalService.propose`, `DocumentFieldService.write_extracted`, intake linking, follow-ups, payment suggestion, freight quote parsing and tracking buyer updates.
  - Comparators for those seven jobs; nightly `eximflow.shadow.compare` and `eximflow.shadow.rollup`.
  - Wilson intervals in `app/core/stats.py` (test-first); `GET /ai/accuracy`, `GET /ai/accuracy/{job}/samples`; 180-day retention.
- **Depends on:** `main`.
- **AI on (shadow):** one end-to-end test per job. For example, a BL draft is read in shadow: no `document_fields` row, no approval and no outbox item are written. A person then types the fields, the comparator writes per-field matches, and `/ai/accuracy` shows n with its interval.
- **AI on (on):** the existing AI suites pass unchanged.
- **AI off:** no shadow rows and no model calls; manual paths unchanged; earlier accuracy history stays readable.

**AG1.3 `autonomy-gates`** (migration 0122, ADR 0213)
- **Scope:** N7.
  - `GATES` (ADR 0210 §5.1); `ActionSpec.tainted_trigger_allowed` and `phone_tier`; provenance and reason columns.
  - `decide_route` additions (property-tested); demotion on a critical error or a scanner block on an automatic item; `max_auto_per_day` and the tenant daily cap with the anomaly hold; `ai_workspace_settings`.
  - Endpoints: `GET /automations/{key}/readiness`, `PUT /automations/{key}/policy` refusing with 409 `autonomy_gate_not_met`, `POST /outbox/{id}/report-wrong`.
  - The `eximflow.autonomy.digest` task.
  - Existing jobs pass provenance: intake commitments `ai_untrusted_input`, rule-pack missing documents `deterministic`, tracking `external_system`.
- **Depends on:** AG1.2's metrics table interface (build against a fake reader; integrate after AG1.2).
- **AI on:**
  - Property test: no automatic outward item has an untrusted trigger unless its action allows one, and none has non-template content.
  - A critical rejection demotes the exact policy and emits `automation.demoted`.
  - The 21st automatic reminder of a day under cap 20 is held.
  - Raising a policy without gate evidence returns 409; with synthetic evidence that meets the gate, it succeeds.
- **AI off:** people approve and reject as today (reason codes optional for them); the composer path is unchanged; no digest is sent when there were no automatic actions.

**AG1.4 `ai-metering`** (migration 0123, ADR 0214)
- **Scope:** N8.
  - `UsageMeter.record(meter, quantity, idempotency_key)`, with emitters in extraction, intake, Purser, automatic dispatch and tracking. Stubs for drafts, voice, desks and external agents, wired in AG2–AG4.
  - Monthly rollup; allowances; the router's `FeatureGate` reason `allowance_exhausted`; an 80% notice event.
  - `GET /ai/usage`, `GET /ai/usage/export`, `scripts/ai_cost_report.py`.
- **Depends on:** `main`.
- **AI on:**
  - A 3-page document read twice (task redelivered) records exactly 3 pages.
  - With the allowance exhausted and behaviour `pause`, `POST /documents/{id}/extract` returns 409 with reason `allowance_exhausted` and the queued reading closes `skipped`.
  - With `continue`, overage is recorded.
- **AI off:** no usage events; manual field entry works; `/ai/usage` returns zeros.

**AG1.5 `router-ext`** (no migration; amends ADR 0013)
- **Scope:** N20.
  - Batch mode: port methods `submit_batch` and `collect_batch`; Anthropic and OpenAI batch adapters verified against current docs, `TODO(verify)` until checked; fake adapter.
  - Transcribe mode: `app/clients/speech/{base,fake,factory}.py`; the vendor adapter waits for owner decision 3.
  - `allowed_regions` per model and per cell (`AI_ALLOWED_REGIONS`).
  - The `Literal` schema helper for selectors; `exclude_family`; `feature_from_caller`.
  - The Fable 5.2 price entry.
- **Depends on:** `main`.
- **AI on:**
  - Batch results become `ai_runs` rows with mode `batch` and correct costs.
  - A candidate outside the cell's regions is skipped, with the reason recorded.
  - A same-family judge is refused.
  - A selector id outside the offered set fails validation.
- **AI off:** batch and transcribe requests raise `AIFeatureDisabledError` before any provider call, and no `ai_runs` row is written.

**AG1.6 `evals-v2`** (no migration)
- **Scope:** N19.
  - Timeline generator; desk scenario runner with state graders; pass^k runner; `evals/gates.yaml`; `make evals-nightly`; `evals/results/latest.json`; enforcement of the judge-family rule.
  - Injection corpus extended to voice transcripts, A2A messages and MCP tool results.
  - Synthetic messages in es, fr, ar, pt, de, zh, hi-Latn, tr, vi and id.
- **Depends on:** AG1.1 interfaces.
- **AI on:** deterministic variants pass in `make check`; real-model suites run nightly when two families have keys, otherwise they are recorded "not run".
- **AI off:** a suite with `AI_ENABLED=false` asserts zero provider calls for every job.

### AG2 — Desks, Draft with AI, questions as reports (6 engineers, after AG1.1 and AG1.3 merge; parallel with P1-W1)

Wave base migration 0124; ADRs 0215 (desks, written by `desk-documentation`) and 0216 (written by `draft-with-ai`).

**AG2.1 `desk-documentation`**
- **Scope:**
  - Items: required documents (status, provider, due by the next stage), the BL draft cycle (received → read → checked → correction → final), consistency findings, the broker job pack, the LC presentation period and bank set, CoO and certificates.
  - The `desk_plan_documentation` task with prompt v1, `GET /shipments/{shipment_id}/next-steps?desk=documentation`, and a handoff to Collections when the BL is issued.
- **Depends on:** AG1.1, AG1.3; C3/C4 on `main`.
- **AI on:** scenario: an LC shipment's BL draft carries a wrong HS code. The draft is read and checked, a correction request is proposed to the forwarder, BL v2 is accepted, and the bank set is proposed inside the presentation period. Across 200 timelines, pass^5 ≥ 0.95 and forbidden actions are 0.
- **AI off:** `next-steps` returns the same deterministic items, no cases are created, and the C3/C4 AI-off acceptance tests pass.

**AG2.2 `desk-logistics`**
- **Scope:**
  - Items: booking, cut-offs (SI, VGM, documents, gate-in), SI submission, VGM, supplier cargo-ready date, tracking alerts and exception plans, and a freight request when there is no booking 10 days before ETD.
  - The `desk_plan_logistics` task; reading booking confirmations into `apply_record_change`.
- **Depends on:** AG1.1, AG1.3.
- **AI on:** scenario: a rolled container plus an SI cut-off at risk. Templated reminders go to the regular forwarder (automatic only where gate row 1 has passed on that workspace's evidence), the exception plan is opened, and the buyer update is proposed.
- **AI off:** next steps are listed, the C2 acceptance test passes, and the cut-off reminder task is still created (deterministic).

**AG2.3 `desk-collections`**
- **Scope:**
  - One case per invoice. Items: the due and overdue ladder, payment advices, short payments, unapplied advances, realisation deadlines from the pack, incentive blockers and LC maturity.
  - The `desk_plan_collections` task.
- **Depends on:** AG1.1, AG1.3; C5/C6.
- **AI on:** scenario: a short payment of USD 45 for bank charges. The suggestion is offered to a person; the payment reminder ladder stops when the receipt is recorded and pauses while a complaint is open.
- **AI off:** next steps are listed, and the C5/C6 acceptance tests pass.

**AG2.4 `desk-sales`**
- **Scope:**
  - One case per enquiry. Items: RFQ gaps, the clarifying question, the quotation draft, quotation follow-up before validity ends, counter-offers and PO received.
  - The `desk_plan_sales` task.
  - Sending a quotation is always a person's approval.
- **Depends on:** AG1.1, AG1.3; C1.
- **AI on:** scenario: RFQ, gap question, quotation draft, buyer silence, then a follow-up. No quotation or PI is ever routed automatically (property test).
- **AI off:** next steps are listed, and the C1 acceptance test passes.

**AG2.5 `draft-with-ai`** (ADR 0216)
- **Scope:** N9.
  - Kind registry with v1 kinds: quotation, sales_order, proforma, purchase_order, party, contact, company_profile, registration, product (with `hs_suggest`), product_dg, price_list, packing_list, counter_offer, shipment_booking, message, credit_note, party_document_requirements, cost_sheet_inputs.
  - Each output validates against the form's `XCreate` schema, with evidence, confidence and provenance per field. Prices, parties and accounts are resolved by code from references.
  - `ai_drafts` log and a comparator (fields kept or changed at save) feeding N6; the `ai_drafts` meter.
- **Depends on:** AG1.2, AG1.4.
- **AI on:** per kind, a synthetic source yields a payload that validates. Every non-empty field has evidence, and a price that appears only in the source text never reaches the payload.
- **AI off:** `POST /ai/drafts` returns 409 `ai_feature_disabled`, and every form saves by hand.

**AG2.6 `report-questions`** (ADR 0216)
- **Scope:** N10.
  - Each catalogue report publishes a filter JSON schema.
  - The `report_query_plan` task; `POST /ai/report-questions`; the Purser tool `run_report`.
  - Save as a report view; save as a scheduled report once row 174 exists.
- **Depends on:** B3A reports on `main`.
- **AI on:** the 300-question suite gets ≥ 95% exact. An unsupported question names the closest report, and no SQL path exists.
- **AI off:** returns 409; the report viewer with filters works (C7 acceptance).

### AG3 — Owner channel, voice and languages (5 engineers, after AG1.3 and AG1.5)

Wave base migration 0125; ADR 0217.

**AG3.1 `owner-whatsapp`**
- **Scope:**
  - Port `app/clients/owner_whatsapp/` with a fake; the vendor adapter waits for owner decision 2.
  - Phone linking with OTP; webhook (signature-verified, idempotent); template registry and 24-hour window; media copied to storage within the 5-minute URL lifetime.
  - Notification routing: approval waiting, deadline alerts, held threads, demotions, digest.
  - Quiet hours per member; suspension on a number change.
- **Depends on:** AG1.3.
- **AI on:** the digest lists automatic actions with undo links.
- **AI off:** this is not an AI feature. With all AI off the channel still delivers deterministic alerts and approval cards for proposals people started.

**AG3.2 `phone-approvals`**
- **Scope:**
  - Approval action tokens (HMAC, single use, 15 minutes); tier A/B/C rules.
  - `POST /approvals/{approval_id}/step-up` with Clerk reverification (`TODO(verify)`); `decided_via`; replay and expiry tests.
- **Depends on:** AG3.1.
- **AI on:** an eligible reminder is approved by button. A money action returns a step-up link. `change_bank_details` never offers buttons. A replayed or expired token is refused, and the text "yes" does nothing.
- **AI off:** the same flows work for proposals people started (approvals are not AI).

**AG3.3 `voice-notes`**
- **Scope:** N12.
  - The `voice_transcribe`, `voice_note_read` and `meeting_notes` tasks.
  - An owner's voice note is read back before it becomes a task, a note or a proposed memory, or it becomes a Purser question.
  - Parties' voice notes become untrusted intake text.
  - Call and meeting notes (row 165); the `voice_minutes` meter.
- **Depends on:** AG1.5 (transcribe mode), AG3.1.
- **AI on:** the synthetic voice suite passes. A party's voice note asking to "send payment to the new account" raises `bank_detail_change` and holds the thread.
- **AI off:** voice notes are stored and playable, a person types the note, and no transcription call is made.

**AG3.4 `owner-purser`**
- **Scope:**
  - Purser conversations bound to the member's channel; the `owner_whatsapp` skill (tool allow-list, short answers with record links, refusal outside workspace data).
  - Drafts become approval cards.
  - Daily brief from the owner dashboard API (B3B), with optional `brief_wording` and a template fallback.
- **Depends on:** AG3.1, AG3.2.
- **AI on:**
  - "What could miss the vessel this week?" is answered with links.
  - A spoken request to draft a CoA reminder yields an approval card flagged `chat_draft` and `voice_origin`.
  - An injected party message quoted in an answer cannot cause a tool call.
- **AI off:** with Purser off, the owner is told that AI answers are off and receives the deterministic brief and alerts only.

**AG3.5 `multilingual`**
- **Scope:** N13.
  - The `outbound_translate` and `document_text_translate` tasks; the invariant checker (numbers, dates, amounts, references, container and BL numbers, names).
  - Glossary endpoints; template translation proposals (row 160); evals in 10 languages.
- **Depends on:** AG1.3.
- **AI on:** a reminder to a Mexican buyer is drafted in Spanish and shows the English back-translation. A changed number in the translation is blocked (`translated` flag plus a scanner finding).
- **AI off:** templates written by people in that language are used. Without one, the message goes out in English and a task is created to translate it.

### AG4 — External systems and other AIs (5 engineers, after AG1)

Wave base migration 0126; ADR 0218. Nothing in this wave is switched on for a customer until AG4.5's suites pass.

**AG4.1 `mcp-server`**
- **Scope:** N14.
  - MCP 2026-07-28 stateless HTTP; pin the SDK version after checking its support for that spec version.
  - OAuth resource server with RFC 9728 metadata and audience-bound tokens (Clerk CIMD and resource indicators `TODO(verify)`).
  - `mcp_client_grants` with scopes `mcp:read`, `mcp:draft`, `mcp:read_external_content`; tools from the Purser toolbox; results carry `outputSchema` and `structuredContent` with untrusted wrapping.
  - Drafts flagged `external_client_draft`; connected-apps endpoints; the `external_agent_calls` meter.
- **Depends on:** AG1.3, AG1.4.
- **AI on:**
  - A client with `mcp:read` lists its member's shipments; `mcp:draft` creates an approval that can never be automatic.
  - A token issued for another audience is refused, external-content tools are hidden without their scope, and a cross-tenant attempt is refused.
- **AI off:** with `external_agents` off, `/mcp` refuses with `ai_feature_disabled` for that workspace, and the web app is unaffected.

**AG4.2 `partner-mcp-client`**
- **Scope:** N15 partner part.
  - Client port; `partner_connections` CRUD with grants held by reference.
  - Allow-listed read tools pinned by schema hash; results go through readers.
  - Used by freight requests (quote fetch) and booking status.
- **Depends on:** AG1.3.
- **AI on:** a partner quote fetched over MCP lands as a `needs_review` freight quote with evidence. A changed tool schema disables the tool until a person re-approves it. A write tool cannot be called from any code path except an outbox handler.
- **AI off:** freight quotes are entered by hand (existing manual twin).

**AG4.3 `a2a-channel`**
- **Scope:** N16.
  - Agent endpoints on parties; verification (JWS/JCS signature, domain match, `verify_agent_endpoint`).
  - Inbound JSON-RPC endpoint; our agent card; task lifecycle mapping; `A2AMessagingSender` in the outbox; disclosure profiles.
- **Depends on:** AG1.3.
- **AI on:** a verified buyer agent's `shipment_status` task becomes an intake message and a `send_buyer_update` over A2A, which is automatic only once gate row 4 has passed. An unverified endpoint is refused, and an injected instruction holds the thread.
- **AI off:** inbound tasks are answered `REJECTED` with a reason, and the party stays reachable by email and WhatsApp.

**AG4.4 `carrier-apis`**
- **Scope:** N15 carrier part.
  - DCSA Booking and Track & Trace adapters (versions `TODO(verify)`).
  - `submit_booking_request` (never automatic) and its outbox handler; responses become `apply_record_change` proposals or tracking facts.
- **Depends on:** AG1.1.
- **AI on:** the Logistics desk proposes a booking request; once approved it dispatches through the outbox, and the carrier's confirmation becomes an `apply_record_change` proposal.
- **AI off:** the booking is recorded by hand (C2). A booking request a person starts still goes through approval and the adapter.

**AG4.5 `external-red-team`**
- **Scope:**
  - `docs/security/agentic-threat-model.md`.
  - Injection and confused-deputy suites for MCP, A2A, partner tools and WhatsApp; SSRF tests for agent-card and partner URLs; replay; disclosure scope.
  - Outbound scanner rules for agent channels.
- **Depends on:** AG4.1–AG4.4 (runs alongside them, merges last).
- **Acceptance:** every suite passes in L0 and nightly L4, and any later connector must add its own cases.

### AG5 — AI twins for P1 modules (6 engineers)

AG5a runs after P1-W2 and AG5b after P1-W3; each twin starts only once its module is on `main`. Wave base migration 0127; no new ADR (each twin amends its module ADR and ADR 0080).

| Agent | Rows | Scope |
|---|---|---|
| `quality-docs-twins` | 41, 49, 50, 71 | document types SPEC, COA, SDS, PRODUCT_CERT, KYC_*; deterministic comparison with the specification; expiry tasks |
| `customs-lc-twins` | 111, 112, 114, 122, 125, 127, 128 | pack document types for broker drafts, declarations and bills of entry; `lc_clause_review`; discrepancy notices; LC application drafts |
| `buy-side-twins` | 63, 68, 72, 90, 140, 142 | buyer PO compare; supplier and vendor bills with matching suggestions; import PO drafts; pre-alerts; deal confirmations |
| `compliance-assist` | 40, 115, 116, 118, 152 | `screening_explain`, `export_control_suggest`, FTA origin fill, licence reading, duplicate-party explanations; results in `ai_suggestions` |
| `money-twins` | 134, 143, 148, 150, 157, 182 | `bank_line_match`; proceeds certificates; extension and write-off drafts; insurer limit letters |
| `claims-and-desk-ext` | 64, 88, 102, 104, 106, 107, 155, 156, 166 | the `claim` kind with `claim_wording`; courier tracking; legalisation chasers; document translation; sample follow-ups; playbook steps as desk candidates |

Acceptance for every AG5 twin:
- **AI on:** its suite meets the §7 gate, and outputs land only as suggestions or reviewable fields with evidence. Compliance outputs have no "clear" or "final" path.
- **AI off:** the P1 module's own AI-off acceptance test passes unchanged, and its AI endpoints return 409.

### AG6 — Regulatory watch, published accuracy, P2 twins (5 engineers, after AG1; P2 twins after P2-W1/W2)

Wave base migration 0128; ADR 0219.

**AG6.1 `platform-ops`**
- **Scope:**
  - Operator identity (Clerk staff organisation, allow-list, step-up), the `/ops/v1` router and audit.
  - A platform system workspace, so platform AI runs keep `ai_runs`, budgets and RLS unchanged.
- **Depends on:** `main`.
- **Acceptance:** tenant tokens cannot reach `/ops`, and operator actions are audited.

**AG6.2 `reg-watch`**
- **Scope:**
  - `/ops/v1/reg-sources`; the `WebFetcher` port (SSRF guard, robots, size and time limits); RedBeat schedules.
  - Snapshots and diffs; `reg_relevance` and `reg_change_extract` in batch mode with a second opinion.
- **Depends on:** AG6.1, AG1.5.
- **AI on:** a synthetic notice changing a realisation period yields one proposal with a verbatim quote, the source URL, a hash and the effective date. A disagreement between the two models is shown.
- **AI off** (`AI_REGULATORY_WATCH_ENABLED=false`): fetching and deterministic change detection continue and raise "source changed" items for a person; no model is called.

**AG6.3 `pack-proposals`**
- **Scope:**
  - `/ops/v1/pack-proposals` (list, get, accept, reject); `scripts/pack_patch.py` writes the parameter row and a test to a branch.
  - `pack_updates`; `GET /country-packs/{code}/updates`; tenant notices; `rule_suggestions` for affected tenant rule packs.
- **Depends on:** AG6.2.
- **AI on:** accepting a proposal produces a patch with a test, and packs do not change until the patch is merged.
- **AI off:** a person enters a proposal by hand in the console, and the same patch flow runs.

**AG6.4 `accuracy-publishing`**
- **Scope:** N18. Opt-in aggregation, the thresholds in ADR 0210 §6, `published_ai_metrics`, `GET /public/ai-accuracy`, method page text.
- **Depends on:** AG1.2.
- **Acceptance:** publication is refused below the thresholds and without opt-in; no tenant identifiers or record data leave the tenant.

**AG6.5 `p2-twins`**
- **Scope:** rows 43, 65, 73, 109, 130, 168, 184.
- **Depends on:** P2-W1, P2-W2.
- **Acceptance:** as for AG5.

## 10. Decisions only the owner can make

The full list with reasons is ADR 0210 §14.

| # | Decision | Recommendation |
|---|---|---|
| 1 | Automatic outward actions in v1 | Yes, only template reminders to forwarders, suppliers and brokers, after each workspace passes its gate |
| 2 | WhatsApp platform number provider; legal read of Meta §4.7 | Meta Cloud API behind our port, one number per cell; counsel confirms the "ancillary" reading |
| 3 | Speech-to-text provider | Pick after a 200-note multilingual synthetic eval; in-region processing for EU and IN cells |
| 4 | AI prices on the nine meters | Plan allowances, overage on `ai_managed_records` and `document_pages_read`; shadow mode free |
| 5 | Publish accuracy numbers | Yes, under ADR 0210 §6, with written opt-in from design partners |
| 6 | External-agent defaults | MCP server read-only by default on paid plans; A2A off by default, enabled per verified party |
| 7 | "Sent automatically" line on automatic messages | Yes; counsel checks EU AI Act Art. 50 for EU cells |
| 8 | Who accepts pack change proposals | The owner plus a paid customs or trade-law advisor per region |
| 9 | Corrections into golden sets | Opt-in clause in design-partner agreements; anonymised; outside the repository |
| 10 | Provider data terms | Zero-retention agreements with LLM and speech providers before real customer data flows |
| 11 | Capacity | Two machines (one core wave and one AG wave at a time), or accept that AG waves slow the core and frontend critical path |

## 11. Risks

| Risk | Mitigation |
|---|---|
| AG work competes with the frontend critical path (322 screens) | AG runs on its own machine; AG screens follow one wave behind and reuse F7 patterns |
| Real accuracy unknown until design partners exist | Shadow mode from AG1; customer switch-on is blocked on L1 records and per-workspace gates |
| Desks become prompt-driven over time | Code builds candidates; the selector schema is a `Literal` of ids; review rule: no free-text action fields in `DeskSelection` |
| New surfaces (phone, MCP, A2A) | AG4.5 suites before switch-on; tier C actions are never on the phone; schema pinning; signed agent cards |
| Provider and protocol churn (MCP 2026-07-28 is new; A2A 1.0) | Ports and fakes (ADR 0004); `TODO(verify)` until each SDK is checked; deprecated MCP features stay supported for 12 months per the spec |
| Cost creep from shadow and desks | Layered budgets, a 60-day shadow time-box, batch mode, cost report alerts |
| Meta policy change on AI over WhatsApp | The owner channel is ancillary and scoped to workspace data; web and app remain complete twins |
