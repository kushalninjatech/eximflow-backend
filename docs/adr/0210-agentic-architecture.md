# 0210 · Agentic architecture: desks over jobs, long-lived cases with short turns, earned autonomy, the owner channel and external agents

- Status: proposed (the owner decides the items in §14; the rest follows from the hard rules)
- Date: 2026-12-02
- Decides: Build Map §18 (the ten "agentic AI brainstorm" questions); replaces BUILD_PLAN §5 "AI waves"
  (AI-1..AI-3) with waves AG1..AG6 in `docs/plans/AI-agentic.md`
- Builds on: ADR 0002, 0013, 0015, 0016, 0021, 0026, 0027, 0046, 0049, 0054, 0057, 0058, 0059, 0060,
  0062, 0080, 0105, 0108
- Amends: ADR 0026 §6 and §10 (gates and automatic demotion), ADR 0080 §1 (a `shadow` mode and new
  feature keys), ADR 0058 (Purser also on WhatsApp and through MCP), BUILD_PROMPT §10 last bullet
  (approving from WhatsApp with signed buttons and step-up)
- Owner direction (2026-12-02): global from day one, and every agentic feature built from day one in
  parallel with the manual core. Hard rule 12 is unchanged: every AI feature has a manual twin and
  every phase is still accepted with AI off. Building in parallel does not mean switching on for
  customers; switching on goes through shadow mode (§6).

User-facing names in this ADR follow hard rule 7: "Documentation desk", "AI", "Suggested by AI".
"Agent" appears only as an internal term.

---

## 1. Context

What exists on `main` (Build Map layer 16, rows 185–201): thirteen bounded AI jobs and Purser. Each job
is a short typed state machine (ADR 0046, 0049) that reads untrusted content only through tool-less
readers (ADR 0016), writes data with evidence (hard rule 5), proposes outward actions through
`ApprovalService.propose` (ADR 0026) and sends only through the outbox (ADR 0027). Shipments have one
writer, `ShipmentCoordinator` (ADR 0002, 0021). Purser is the only open-ended loop; once it reads
untrusted content, it may call no more tools in that turn (ADR 0059). Every feature has a switch (ADR 0080).

What is missing for "agentic":

- nothing plans across steps and records, for example "this LC shipment needs the BL draft checked, a
  correction, then the bank set inside 21 days";
- autonomy rests on approval streaks measured on synthetic data, with no real accuracy;
- owners have no channel to use from the phone;
- there is no position on other companies' systems and AIs, no AI metering, and no way for AI to
  help keep 19 country packs current.

What current practice says (sources in §16):

- **Agents vs workflows.** Anthropic separates *workflows* (predefined code paths) from *agents*
  (the model directs its own process). It advises the simplest solution that works.
- **Long-running agents.** Anthropic's long-running agents keep their state outside the context
  window: a structured progress file, an append-only session log, and a separate evaluator. Its
  harness notes say "compaction isn't sufficient".
- **Cost of multi-agent systems.** Multi-agent systems use about 15× the tokens of chat, and they are
  a poor fit for tasks that share context.
- **Prompt injection is not solved.** Anthropic and OWASP both say so. The published defences are
  architectural:
  - the action-selector pattern;
  - plan-then-execute;
  - the dual-LLM / CaMeL split, so that once untrusted input is read, "it is impossible for that
    input to trigger any consequential actions";
  - avoiding the "lethal trifecta".
- **MCP** (spec 2026-07-28) is a stateless request/response protocol.
  - Its authorization is OAuth 2.1 with RFC 9728 protected-resource metadata and RFC 8707 resource
    indicators.
  - Token passthrough is forbidden.
  - The spec says tool annotations from untrusted servers are untrusted.
- **A2A** reached v1.0 in March 2026 under the Linux Foundation. Its agent cards can be signed
  (JWS + JCS).
- **WhatsApp.** The Business Platform terms (§4.7, last modified 23 Sep 2026) prohibit
  general-purpose AI assistants where AI is the "primary (rather than incidental or ancillary)
  functionality".

## 2. Decision in one page

1. **Three layers on the core.**
   - **Jobs:** the existing bounded workflows plus new readers.
   - **Desks:** role-level planners that own *cases* across records for weeks.
   - **Owner interfaces:** web/app, WhatsApp, and an MCP server for the customer's own AI clients.

   Desks are workflows with a model *selection* step, not tool-calling loops. Purser stays the only
   open-ended loop (§3).
2. **A long-running shipment AI is a long-lived case with short, stateless turns.** The plan is
   recomputed deterministically from Postgres each turn; the turn log is append-only. Desks never
   write record state; they submit typed commands through an allow-listed `AIGateway` or propose
   through `ApprovalService` (§4).
3. **Autonomy is earned per (automation × action type × recipient class) against gates that read
   measured accuracy** from shadow mode and approvals.
   - A missing gate means "always ask".
   - Raising a level is always a person's act.
   - Demotion after a critical error is automatic.
   - In v1 only template-worded outward actions can be automatic (§5).
4. **Shadow mode** runs a job on real events without showing or sending anything. It compares the job's
   output with what the person then did by hand, and publishes per-job accuracy with confidence
   intervals (§6).
5. **WhatsApp is an owner interface, not the only one.** It carries digests, approval cards with signed
   one-time buttons (step-up on the web for risky tiers, never for bank details or deletion),
   questions to Purser over the workspace's records, and voice notes (§7).
6. **Other companies' systems and AIs are counterparties, never tools our models drive.** What they
   send is untrusted content for readers; what we send is a message or action through Approvals and
   the outbox to an endpoint held in master data. MCP is used both ways (server for customers' AI
   clients; code-driven client for partner systems), and A2A is one more message channel (§8).
7. **Meters, not prices:** nine meters recorded per workspace; the owner sets prices (§9).
8. **Regulatory watch** proposes country-pack changes with citations. A person on our side accepts
   them, and they ship as reviewed code. AI never edits a pack (§10).
9. **The never list** is global and enforced in code and in the database (§11).

## 3. Layers and words

```
 Owner interfaces   web/app screens · WhatsApp (owner channel) · MCP server for customers' AI clients
      │ questions, approvals (buttons / step-up), voice notes, digests
 Desks              documentation · logistics · collections · sales      (one case per desk × record)
      │ open items + candidate actions built by code; a model may only choose among them
 Jobs               intake · extraction · check · compose · follow-ups · tracking · freight · collections
                    · requirement analysis · exception planner · Purser · new readers (§12)
      │ typed outputs with evidence and provenance
 Gates              AIGateway → ShipmentCoordinator / module services (internal, allow-listed)
                    ApprovalService → outbox (anything outward or any commitment)
```

| Term | Meaning | Lives in |
|---|---|---|
| Job | A bounded workflow: one trigger, seconds to minutes, ends at an approval (ADR 0002) | `app/ai/graphs/`, `app/services/*` |
| Desk | A planner for one role across a record and its linked records | `app/ai/desks/<desk>/` |
| Case | The durable state of a desk on one record: open items, links, next wake, budget | `desk_cases` |
| Turn | One short desk run triggered by an event, a timer or a person | `desk_turns` (append-only) |
| Candidate | A fully parameterised action built by code (job to start, command, proposal, task, wait) | in memory, recorded on the turn |
| Gate | Where AI output becomes state: `AIGateway` (internal) or `ApprovalService` (outward) | `app/services/ai_gateway.py`, `approval_service.py` |

## 4. Desks (Q2) and the long-running shipment AI under the one-writer rule (Q3)

### 4.1 Four desks

| Desk (feature key) | Case per | Wakes on | Starts jobs | Internal commands | Outward proposals (action types) |
|---|---|---|---|---|---|
| Documentation (`documentation_desk`) | shipment; links: sales order, LC, invoices | required-document changes, document uploaded/read/checked, discrepancy opened/resolved, LC presentation countdown, bank submission events | extraction re-read, check run, compose (draft only), correction request | `shipment.task_add`, `shipment.requirements_refresh`, `documents.generate_draft`, `checks.run`, `follow_ups.open` | `request_amendment`, `send_document`, `send_message`, `send_reminder`, `finalize_document`, `apply_record_change`, `government_filing` (draft only) |
| Logistics (`logistics_desk`) | shipment; links: booking, freight quotes, containers | booking/cut-off changes, tracking alerts, exception plans, SI/VGM status, supplier cargo-ready dates | follow-ups, freight RFQ, exception planner, tracking refresh | `shipment.task_add`, `shipment.risk_refresh`, `follow_ups.open`, `exceptions.open_plan` | `send_reminder`, `send_message`, `submit_shipping_instructions`, `send_buyer_update`, `submit_booking_request`, `select_freight_quote`, `apply_record_change` |
| Collections (`collections_desk`) | invoice; links: shipment, LC, realisation record, incentive claims | invoice issued/due/overdue, payment advice read, receipt recorded, realisation deadline, incentive blocker, LC maturity | payment-advice reading, refund-blocker analysis | `tasks.add`, `follow_ups.open` | `send_payment_reminder`, `request_amendment`, `send_message` |
| Sales (`sales_desk`) | enquiry; links: quotation, sales order | enquiry created, RFQ analysed, quotation sent/expired, counter-offer read, PO received | requirement analysis, quotation draft, PO-vs-quote compare | `tasks.add`, `requirements.analyse`, `quotations.draft` | `send_message` (clarifying questions), `send_reminder` (quote follow-up), `send_document` (quotation, PI) |

A compliance desk (screening, licences, origin) is deferred until the P1 compliance modules exist. Its
items run inside the documentation desk until then.

### 4.2 A turn

`app/ai/desks/runtime.py` runs one turn per case at a time. It holds a Redis lock `desk:case:<id>`; an
event that arrives during a turn sets a re-run flag. Events are coalesced for 60 s. A turn runs these
steps:

1. **Snapshot** (`<desk>/snapshot.py`, pure read). The record, its linked records, the computed
   required documents, deadlines from packs, confirmed memories, and the versions of every record read.
   - Facts carry **provenance**: `person`, `master_data`, `deterministic`, `external_system`
     (schema-validated carrier/bank data), `ai_trusted_input` or `ai_untrusted_input` (typed output of
     a reader over email, WhatsApp, PDF, web or external-agent content).
   - The snapshot holds **no free text from outside the company**. Reader outputs enter only as typed
     values (enums, dates, amounts, references) with their provenance.
2. **Open items** (`<desk>/rules.py`, pure, test-first): an ordered checklist with dependencies and
   deadlines. Examples: "BL draft not received; docs cut-off in 30 h", "Invoice INV-0042 overdue
   5 days", "LC presentation period ends in 6 banking days".
   - This is the plan. It is **recomputed from facts every turn**, so it cannot drift or be edited by
     a model. This is our version of the long-running harness's JSON feature list.
   - It is also the manual twin: the same list is the "Next steps" panel a person works from with AI off.
3. **Candidates** (`<desk>/candidates.py`, pure). Each open item gets zero or more fully parameterised
   candidates: `StartJob`, `SubmitCommand`, `ProposeApproval`, `AskPerson` or `Wait`.
   - Recipients come from master data, amounts from records, and wording from templates.
   - Each candidate has a deterministic id and a default priority.
4. **Selection.** If every item has at most one candidate, take them all in default order and call no
   model. Otherwise call the desk's selector task (`desk_plan_<desk>`, structured output) with the
   snapshot and the candidates.
   - Output is `DeskSelection`: `selected[{candidate_id, defer_until?, reason_code}]` plus a note of at
     most 500 characters. The output schema's `candidate_id` is a `Literal` of exactly the offered ids,
     built per call.
   - This is the **action-selector pattern**: the model cannot invent an action, a recipient, an amount
     or a free-text message.
   - Validation rejects deferrals past an item's deadline and more than one candidate per item.
5. **Execute through the gates.**
   - `SubmitCommand` goes to `AIGateway.submit(actor=AIActor(desk, case, turn), command,
     expected_versions)`.
   - `ProposeApproval` goes to `ApprovalService.propose` with `desk_case_id`, `desk_turn_id` and the
     provenance (§5.2).
   - `StartJob` enqueues the job with the case as correlation id.
   - An approval ends that item's step (ADR 0002); the turn continues with other items and never waits.
6. **Record.** One `desk_turns` row holds the trigger, snapshot hash, record versions, items,
   candidates, selection, `ai_run_id`, results, status (`completed|stale|deferred|failed|skipped`) and
   cost. The case gets `open_items`, `next_wake_at` (the earliest deadline or deferral) and a
   `desk.turn.completed` event on `/stream`.

A turn holds no transaction across a model call. A `ConflictError` on any expected version ends the turn
`stale` and schedules an immediate re-plan from a fresh snapshot.

### 4.3 Working across records

A case has links (`desk_case_links`: subject type, id, role). A change to any linked record wakes the case.
Desks do not talk to each other through a model. One desk hands work to another through a
`desk.handoff` domain event that wakes the other desk's case. For example, the Documentation desk sees
the BL issued, and the Collections desk then plans the bank presentation timeline.

Conflicts between desks are settled by the gates (coordinator row lock and version), not by negotiation.
This follows the evidence that multi-agent setups cost ~15× the tokens and do poorly when context is
shared.

### 4.4 One writer, kept

- **Shipments.** A desk never writes shipment tables.
  - `AIGateway` accepts from AI actors only these `ShipmentProposal` kinds: `TaskAdded`, `TaskUpdated`
    (tasks the desk created), `RiskRefreshRequested` and `RequirementsRefreshRequested`. Each is
    submitted to `ShipmentCoordinator.apply` with the case's expected version.
  - Any other change becomes an `apply_record_change` approval, for example "set ETD from the
    forwarder's booking confirmation" or "record container MSCU1234565 from the BL draft". This is a
    new decision action type, internal (`applies_internally`).
  - Its payload is the typed proposal plus the expected version and evidence refs. On approval, an
    `ApprovalApplier` submits it to the coordinator as the approving person. A stale version is 409,
    and the desk re-plans.
- **Other aggregates** (orders, invoices, documents, LCs, inbox) register the `AICommand`s they accept
  from AI actors in `app/services/ai_gateway.py`. Anything not registered is refused with 403
  `ai_command_not_allowed` and audited. Commands run through the module's normal service, with audit
  actor `ai:<desk|job>`.
- **No long-running model context exists.** A case can live for months while every turn is seconds
  long. This is the "session log outside the context window" pattern, built on our RLS tables. Hosted
  agent runtimes would keep that state outside our cells and outside row-level security.

### 4.5 Switches, budgets, manual twin

- Each desk has its own feature key, and `off|shadow|on` (§6).
  - Off: no case is created and no turn runs, but `GET /shipments/{id}/next-steps` (deterministic open
    items) still works.
  - Shadow: turns run, but candidates execute in dry-run into `shadow_runs`.
- Budgets: a per-case monthly budget (`desk_cases.budget_usd_month`, default USD 0.50) on top of the
  tenant daily budget (ADR 0013). A case over budget stops calling its selector and falls back to
  default order (still deterministic).
- At most 12 turns per case per day.

## 5. Earned autonomy: which jobs first (Q1) and what earns trust (Q5)

### 5.1 Gates

`app/core/autonomy_gates.py` holds `GATES: dict[(ActionType, RecipientClass), Gate]`. It is code, changed
by review. `PUT /automations/{key}/policy` refuses a level above `always_ask` with 409
`autonomy_gate_not_met` unless the gate passes. **An action × class with no gate can never be raised.**
A gate checks, over shadow comparisons and real approvals for this workspace:

- the sample count;
- the Wilson 95% lower bound of the approve-as-is (or shadow-match) rate;
- zero critical errors in the last 200 items;
- pass^5 on the job's golden set (all five trials right, not one of five);
- a daily cap per policy (`max_auto_per_day`).

| Order | Action × recipient class | Level it can earn | Min samples | Lower bound | Golden pass^5 | Cap/day |
|---|---|---|---|---|---|---|
| 1 | `send_reminder` × `regular_forwarder` (SI, VGM, docs cut-off, BL draft chasers) | `act_then_tell` | 30 | 0.95 | 0.99 | 20 |
| 2 | `send_reminder` × `supplier` (certificates, cargo-ready date, documents) | `act_then_tell` | 50 | 0.95 | 0.99 | 20 |
| 3 | `send_reminder` × `other` (broker, line, trucker), including overdue promises | `act_then_tell` | 50 | 0.95 | 0.99 | 20 |
| 4 | `send_buyer_update` × `customer` (departed, arrived, ETA slip: facts only) | `ask_if_unsure` → `act_then_tell` | 100 | 0.98 | 0.995 | 10 |
| 5 | `send_payment_reminder` × `customer`, rungs 1–2, no open complaint or dispute | `ask_if_unsure` | 100 | 0.98 | 0.995 | 10 |
| 6 | `submit_shipping_instructions` × `regular_forwarder` (generated SI, check passed) | `ask_if_unsure` | 100 | 0.98 | 0.995 | 10 |
| — | quotations, PIs or any `send_document` to a customer; `send_document` to a bank; anything to `new_recipient` or `government`; every NEVER_AUTOMATIC type | never (no gate) | — | — | — | — |

Internal AI writes do not reach customers and keep their existing thresholds:

- auto-link (ADR 0050);
- auto-accept of fields (ADR 0048, 99.5% calibrated precision);
- filing attachments (ADR 0049);
- desk tasks and follow-ups opened from deterministic triggers.

Their metrics still show on the dashboard.

### 5.2 Provenance and the v1 wording rule

Approvals gain `trigger_provenance` (the least trusted provenance of the facts that triggered the
candidate) and `content_provenance` (`template | ai_text | ai_text_untrusted_context`).
`decide_route` adds three conditions:

- **Untrusted trigger.** `trigger_provenance = ai_untrusted_input` routes to a person (risk flag
  `untrusted_trigger`), unless the action's spec sets `tainted_trigger_allowed`.
  - Only `send_reminder` with template content sets it. A crafted email can at most make us send an
    extra templated reminder to a contact already in master data.
- **AI text.** `content_provenance ≠ template` routes to a person (risk flag `ai_free_text`).
  **In v1 every automatic outward message is template-worded**: the AI chooses whether, when, to
  which master-data contact and which template, never the words.
  - A later "AI wording" gate needs pass^5 ≥ 0.995 on key facts plus a judge from another model
    family. It is not in v1.
- **Caps.** A tenant-wide cap on automatic outward actions (default 100/day). A day above 3× the
  30-day median holds further automatic items for a person.

### 5.3 Demotion and the "told you" loop

- **Critical errors** are recorded as `reject_reason_code` on rejections, "report wrong" on automatic
  items (`POST /outbox/{id}/report-wrong`) and undo reasons. The codes are `wrong_recipient`,
  `wrong_record`, `wrong_fact`, `wrong_language`, `duplicate`, `not_needed` and `tone`. The first four
  are critical.
- **A critical error, or an outbound-scanner block on an automatic item, lowers that exact policy to
  `always_ask` at once.** It sets `demoted_at`/`demoted_reason` and notifies the owner. This amends
  ADR 0026 §10: lowering is safe to automate, while raising stays a person's act.
- **"Told you" digest** (`eximflow.autonomy.digest`): in-app, email and WhatsApp (§7), per member
  schedule. It lists every automatic action since the last digest, with undo while inside the window
  and "this was wrong".

### 5.4 What an owner sees before saying "act, then tell me"

`GET /automations/{key}/readiness` (Automations screen AI-06) shows, per action × recipient class:

- the current level and the gate's progress ("27/30 samples · lower bound 0.96 ≥ 0.95 ✓ · 0 critical ✓ ·
  golden 0.993 ✓");
- volume over 30 days;
- approve-as-is, edit and reject rates, rejects by reason code;
- critical errors with the date of the last one;
- undo count;
- shadow agreement (with interval);
- coverage (the share of the work the AI handled);
- median minutes from trigger to proposal against the person's median before AI;
- cost per item;
- five recent examples of what it sent or would have sent.

## 6. Shadow mode and published accuracy (Q8)

- **Mode.** `ai_feature_settings` gains `mode` (`off|shadow|on`). The effective mode is the stricter of
  the deployment default (`AI_DEFAULT_MODE`, `shadow` for the design-partner phase) and the workspace
  setting.
  - In `shadow`, jobs and desks run and models are called. Instead of proposing, writing fields,
    linking or sending, they write `shadow_runs` (job, subject, proposed output, `ai_run_ids`).
  - Staff see nothing and the manual path is untouched. `ApprovalService.propose`,
    `DocumentFieldService.write_extracted`, intake linking and the desk gateway each take a
    `ShadowSink` when the mode is `shadow`.
- **Comparators** (`app/services/shadow/comparators/<job>.py`, deterministic) match a shadow run against
  what the person later did. They write `shadow_matches` (verdict
  `match|partial|miss|false_positive|no_human_action`, per-field scores, `critical_error`).
  - Extraction: per field against what the person typed.
  - Linking: same record.
  - Intent: the person's next action.
  - Follow-ups: a message to the same party about the same item within ±24 h, or the item arriving
    first.
  - Payment matching: the person's allocation.
  - Freight quote reading: the person's quote lines.
  - Buyer updates: a person-sent update.
  - Desks: agreement on the next action per open item.
  - Free text is graded on key facts first. A judge runs only for wording quality, and it must come
    from a different model family than the generator.
- **Metrics** roll up nightly into `ai_job_metrics_daily` (job, action, recipient class, metric, value,
  n), served by `GET /ai/accuracy` and `GET /ai/accuracy/{job}/samples`. Every rate carries its sample
  size and Wilson interval.
- **Publishing.** A number is published (landing page, sales material) only when n ≥ 500 items from
  ≥ 3 design-partner workspaces over ≥ 30 days.
  - Each workspace opts in (`share_accuracy_stats`), and only aggregated counts leave the tenant.
  - It is published with its interval and a method page.
  - Synthetic-set numbers are labelled synthetic and never presented as real-world accuracy.
- **Golden sets from real work.** Corrections enter golden sets only with tenant opt-in, anonymised,
  outside the repository (hard rule 10), in an encrypted eval bucket per cell.

## 7. WhatsApp as an owner interface, with voice and step-up (Q6)

**Answer: yes, as the phone interface for owners and approvers next to web and app. It is not the only
interface.** Everything it does can be done on the web.

- **Number and identity.**
  - One EximFlow WhatsApp Business number per cell (platform account, not the tenant's Composio
    connection), behind `app/clients/owner_whatsapp/{base,<vendor>,fake,factory}.py`.
  - A member links a phone on the web: an OTP over WhatsApp creates `user_channels` (global, per user:
    E.164 number, verified_at, opt-in, locale, active workspace).
  - A person in several workspaces switches with a button. A number change, or re-registration
    detected by the provider, suspends phone approvals for 24 h and requires re-linking on the web.
- **What arrives.**
  - Digests (list messages).
  - Alerts: deadline risk, held fraud threads, demotions.
  - Approval cards: summary, recipient, key facts and up to three reply buttons: Approve / Reject /
    Open.
  - Outside the 24-hour service window, only pre-approved utility templates are used
    (`approval_waiting`, `daily_brief`, `deadline_alert`).
- **Approving.**
  - A button payload is a one-time token: HMAC over approval id + version + user + expiry (15 min).
    It is stored hashed in `approval_action_tokens` and is single use.
  - `ApprovalService.approve` re-checks the member's permission and approval limit and records
    `decided_via = whatsapp`.
  - **Free text never approves anything.**
- **Approval tiers.**

  | Tier | Covers | How it can be approved |
  |---|---|---|
  | A | Messages to known recipients with no risk flags; `finalize_document`; `confirm_memory` | By button |
  | B | Anything `affects_money`; any risk flag (first contact, scanner, untrusted context, voice origin); amounts above the member's new `phone_approval_limit`; `submit_booking_request`; `adopt_rule` | **Step-up**: the button opens the app/web, which requires a Clerk session re-verified within 5 minutes (2FA or passkey; Clerk reverification `TODO(verify)`) |
  | C | `change_bank_details`, `delete_data`, `verify_agent_endpoint`, autonomy policy changes, AI switch changes | **Never from the phone channel**: web/app with step-up only |
- **Questions and voice.**
  - The owner's text or voice note goes to a Purser conversation bound to their channel (same planner,
    tools, permissions and taint rule; skill `owner_whatsapp` narrows tools and formats answers as
    short text with record links).
  - Voice notes run through the `SpeechToText` port (task `voice_transcribe`, feature `voice_notes`).
    The transcript is stored in `voice_transcripts` with the audio in object storage.
  - Anything Purser drafts from a voice request carries `voice_origin`.
  - A note meant as a record ("note: Al Noor wants sortex report on every cumin order") is read back
    ("Here is what I understood … [Save] [Cancel]") before it becomes a task or a *proposed* memory.
  - Voice notes **from parties** in the tenant's WhatsApp inbox are untrusted messages. Their
    transcript goes through intake like any text.
- **Policy fit.**
  - The channel is ancillary to a trade back-office product: answers are restricted to the
    workspace's records, and Purser refuses general-purpose chat.
  - This is the reading of Meta's §4.7 that we rely on; the owner should have counsel confirm it
    (§14).
  - Media URLs expire in 5 minutes, so the webhook worker copies audio to storage at once.

## 8. Other companies' systems and AIs (Q4)

**Principle:** an external system or AI is a *counterparty channel*.

- Inbound content from it is untrusted: readers only, typed output, provenance `ai_untrusted_input`,
  taint (ADR 0059).
- Outbound content to it is a message or action through Approvals and the outbox, addressed to an
  endpoint held in master data.
- No model chooses to call an external tool. Code calls allow-listed operations.

| Connector | Direction | Identity and auth | Limits | Approvals |
|---|---|---|---|---|
| **Carrier and forwarder APIs** (DCSA Track & Trace and Booking, Terminal49, ADR 0055) | both | tenant's API credentials in the secret manager; per-provider adapter | schema-validated responses (`external_system` provenance); no portal scraping or CAPTCHA bypass (BUILD_PROMPT §8.9) | booking requests are `submit_booking_request`, **never automatic** (they commit money) |
| **EximFlow MCP server** for customers' own AI clients (`/mcp` per cell, spec 2026-07-28, stateless HTTP) | in | OAuth 2.1, Clerk as authorization server; RFC 9728 metadata at `/.well-known/oauth-protected-resource`; audience-bound tokens (RFC 8707); no token passthrough; `mcp_client_grants` per member and client, revocable (`TODO(verify)`: Clerk support for CIMD and resource indicators; Python SDK support for 2026-07-28) | tools = Purser's read and draft tools ∩ member permissions ∩ grant scopes (`mcp:read`, `mcp:draft`); tools returning outside content (`search_messages`, `search_documents`) need `mcp:read_external_content`, off by default, because we cannot enforce taint inside someone else's client; per-grant rate limits | every draft carries `external_client_draft` → always a person in our Approvals |
| **Partner MCP client** (a forwarder's or supplier's MCP server) | out | per-tenant OAuth grant stored by reference (`partner_connections`); never our users' tokens | only allow-listed read tools, each pinned by a hash of its schema (a changed schema disables it until a person re-approves); results go to readers, never to a planner | a partner's write tools are never called by models; if used at all, only from an outbox handler after approval |
| **A2A channel** (buyer procurement bots, supplier and forwarder agents; A2A v1.0) | both | `party_agent_endpoints` on a party: agent card URL, signature keys; the card must be JWS-signed, its domain must match the party's domain, and a person verifies it (`verify_agent_endpoint`, never automatic); inbound endpoint `/a2a/v1/{workspace}` (JSON-RPC binding) | inbound tasks become `messages` with channel `a2a` and go through intake; accepted skills: `request_quotation`, `shipment_status`, `document_request`; anything else is rejected; disclosure limited to that party's own records and the fields in its disclosure profile; size and rate limits per endpoint | replies are `send_message` / `send_buyer_update` / `send_document` over `a2a`; status updates can earn autonomy (gate row 4); a quotation never can |

We do not use two hosted options for tenant data:

- Anthropic's MCP connector in the Messages API: it is beta, tools-only and not covered by zero data
  retention.
- Managed Agents: their state lives outside our cells and row-level security.

Both are re-evaluated when those conditions change.

## 9. How AI is metered (Q7)

`ai_usage_events` records each event: tenant, time, meter, quantity `NUMERIC(18,4)`, unit, subject,
`ai_run_ids`, feature, idempotency key. The table is partitioned monthly and rolls up into
`ai_usage_monthly`.

| Meter | Unit | Counted when |
|---|---|---|
| `document_pages_read` | page | an extraction run finishes a page (`succeeded` or `needs_review`) |
| `messages_analysed` | message | an intake card is written (not `deferred`) |
| `ai_drafts` | draft | "Draft with AI" returns a form, or an AI-worded message/document is proposed |
| `autonomous_actions` | action | an automatic approval is dispatched and not undone |
| `assistant_questions` | question | a Purser turn completes (web, WhatsApp or MCP) |
| `voice_minutes` | minute (0.1 precision) | a transcription succeeds |
| `ai_managed_records` | record-month | a record had at least one desk case open for at least one day in the month |
| `external_agent_calls` | call | an MCP tool call is served or an A2A task is handled |
| `tracked_containers` | container-month | existing tracking (provider pass-through) |

- **Never billable:** shadow runs, evals, regulatory watch, deferred or failed runs.
- **Cost:** internal `cost_usd` per meter comes from `ai_runs` (ADR 0015) for margin reporting.
- **Allowances:** `ai_usage_allowances` per workspace come from the plan. At 80% the owner is notified.
  At 100% the workspace's chosen behaviour applies:
  - `pause`: the router refuses with reason `allowance_exhausted`, shown in `/ai/features`, and
    manual twins carry on;
  - `continue`: usage is billed as overage.
- `GET /ai/usage`, `GET /ai/usage/export`. **Prices are the owner's decision** (§14).

## 10. Country packs and AI: regulatory watch (Q9)

Packs stay code with effective-dated parameters (ADR 0012, 0105), reviewed like code. **AI never edits a
pack, a rule pack or a tenant's rules.** The pipeline:

1. **Sources.** `reg_sources` is a global table: pack, regulator, URL, kind (`html|pdf|rss|api`),
   schedule, terms checked. A person on our side maintains it.
2. **Fetching.** `WebFetcher` port with an SSRF guard. Robots and terms are respected, and no login
   walls are crossed. Each snapshot is stored in object storage with its SHA-256 in `reg_snapshots`.
   Changes are detected deterministically (hash, then text diff).
3. **Relevance and extraction.**
   - `reg_relevance` (decide tier) asks whether a change concerns a pack's parameters, declarations,
     incentives, tax ids or documents.
   - `reg_change_extract` (frontier tier, quarantined reader; second opinion from another family)
     produces a typed `PackChangeProposal`: target key, current value, proposed value, effective
     from/to, and citations `{url, retrieved_at, sha256, quote, locator}`.
   - Quotes are checked verbatim against the snapshot. A disagreement between the two models is shown,
     not resolved.
4. **Review.** `pack_change_proposals` is reviewed in the operator console (`/ops/v1/pack-proposals`,
   platform staff only). Accepting runs `scripts/pack_patch.py`. It writes the parameter row and a
   test case into a branch for normal review and CI; there is no automatic merge.
5. **Release.** The release records a `pack_updates` entry with the sources. Workspaces that enabled
   the pack see "Pack update" with citations (`GET /country-packs/{code}/updates`).
   - Where a tenant's own rule pack depends on the changed fact, a `rule_suggestions` row is proposed.
     Adopting it is `adopt_rule`, which is never automatic.

## 11. The never list (Q10)

Global, every country, whatever a customer configures or asks. Each rule names where it is enforced.

| # | The AI never… | Enforced by |
|---|---|---|
| 1 | moves money, initiates a payment, or tells anyone to pay to an account taken from a message | `move_money` NEVER_AUTOMATIC (code + CHECK); outbound scanner (bank details to non-banks) |
| 2 | changes or accepts bank details (ours or a party's) | `change_bank_details` NEVER_AUTOMATIC + second-person verification (ADR 0079); tier C (web only) |
| 3 | files, submits or signs anything with a government system | `government_filing` NEVER_AUTOMATIC; packs draft only (hard rule 9) |
| 4 | makes or changes a commitment to a buyer or supplier: price, quantity, dates, Incoterm, payment terms; accepting orders, counter-offers or LC amendments; sending quotations | `change_buyer_commitment`, `accept_lc_amendment` NEVER_AUTOMATIC; no gate for quotation/PI `send_document` |
| 5 | contacts a new recipient, or an address that is not in master data, or adds a contact from message text | `new_recipient` sensitive class; recipients resolved by id (ADR 0026); contact proposals only |
| 6 | deletes, archives or cancels records | `delete_data` NEVER_AUTOMATIC; `AIGateway` has no such commands |
| 7 | clears a sanctions or denied-party hit, or decides a final classification (HS, ECCN, SCOMET, dual-use) | screening and classification assist only propose with evidence; the final value is a person's field |
| 8 | signs or stamps as a person, or applies a digital signature | no signature command exists for AI actors |
| 9 | discloses one party's data to another (prices, costs, margins, other buyers) or answers outside a counterparty's scope | outbound scanner; A2A disclosure profiles; MCP grants ∩ permissions; field-level hiding |
| 10 | raises its own autonomy, edits its prompts, skills, gates or policies, approves its own proposals, or confirms its own memories or rules | gates in code; `confirm_memory`/`adopt_rule` NEVER_AUTOMATIC; approvals require a person or an owner-set policy |
| 11 | acts on instructions found in content (email, WhatsApp, PDF, web, voice from parties, external agents, partner tools) | readers have no tools; taint (ADR 0059); provenance routing (§5.2) |
| 12 | sends anything except through the outbox, or bypasses quiet hours and rate limits for automatic sends | ADR 0027; `AIGateway` has no send command |
| 13 | gives a final legal or tax determination | compliance outputs are labelled "Suggested by AI" with sources; the person's field is the record |
| 14 | presents itself as a person | automatic messages and A2A replies carry the company's sender identity and an "automated" marker (wording: §14) |
| 15 | uses one workspace's data for another's answers, memories, evals or shared models without opt-in | RLS; `VectorRepository` tenant filter; opt-in flags for golden sets and published metrics |

## 12. Models, providers and tasks

- **Tiers stay as in ADR 0013.** New agentic tasks:
  - desk selectors `desk_plan_{documentation,logistics,collections,sales}`: `fast` tier, primary
    `claude-sonnet-5-5`, fallbacks `gpt-6.1-terra`, `gemini-3.8-flash`; structured, effort low;
  - `form_draft_text`, `form_draft_vision` and `hs_suggest` ("Draft with AI"), and
    `report_query_plan`;
  - `outbound_translate`, `document_text_translate`, `voice_transcribe` (mode `transcribe`),
    `voice_note_read`, `meeting_notes`, `brief_wording`;
  - `lc_clause_review`, `screening_explain`, `export_control_suggest`, `claim_wording`,
    `bank_line_match`;
  - `shadow_judge`, `reg_relevance`, `reg_change_extract`.

  The full list with tiers is in the plan.
- **Fable 5.2** (`claude-fable-5-2`, twice the Opus price) is on no default path. It may be tried only as
  an eval candidate where Opus 5.5 fails a golden set.
- **Router extensions** (amendment to ADR 0013, wave AG1):
  - `mode: batch` (provider batch APIs, 50% cheaper) for shadow judging, regulatory extraction and
    nightly re-evaluation;
  - `mode: transcribe` for speech;
  - `allowed_regions` per model and cell for data residency;
  - per-call `Literal` schemas for selectors.
- **Two families.** Second opinions (ADR 0046) and LLM judges use a different family from the
  generator; the eval harness refuses a same-family judge. This is a precaution against self-preference
  bias, not an Anthropic requirement.

## 13. Switches and manual twins (hard rule 12)

New feature keys (ADR 0080 table; CHECK extended by migration):

| Key | AI part | Manual twin |
|---|---|---|
| `documentation_desk`, `logistics_desk`, `collections_desk`, `sales_desk` | cases, turns, selections, proposals | the deterministic "Next steps" panel per record and every existing manual action |
| `form_drafts` | "Draft with AI" on every editor (`POST /ai/drafts`) | the same form typed by hand |
| `report_questions` | questions answered as reports | the report viewer with filters |
| `voice_notes` | transcription of owner and party voice notes; call notes | listen and type the note or task |
| `translation` | outbound drafts and document free text in the party's language, with back-translation | write in that language; template translations by people |
| `external_agents` | the MCP server's tools, A2A intake and replies | the web app; email/WhatsApp to the same party |
| `compliance_assist` | HS/ECCN suggestions, screening hit explanations | choose the code and clear the hit by hand |

Regulatory watch is a deployment switch only (`AI_REGULATORY_WATCH_ENABLED`); its tenant-facing part is
read-only notices.

Each key and each desk honours `off|shadow|on`.

## 14. Decisions only the owner can make

| # | Decision | Recommendation |
|---|---|---|
| 1 | Are any outward actions automatic in v1? | Yes, only gate rows 1–3 (template reminders to forwarders, suppliers, brokers), and only after the gate passes on that workspace's own data |
| 2 | WhatsApp provider for the platform number, and a legal read of Meta terms §4.7 | Meta Cloud API directly behind our port, one number per cell; counsel confirms the "ancillary" reading before launch |
| 3 | Speech-to-text provider (paid) | Choose after a 200-note synthetic eval (Hinglish, Arabic, Spanish, Mandarin) among `gpt-transcribe`, Google Chirp 3 and ElevenLabs Scribe v3; require in-region processing for EU/IN cells |
| 4 | AI pricing on the nine meters | Plan allowances with one headline overage meter (`ai_managed_records`) plus `document_pages_read`; shadow mode free; no charge for `needs_review` re-reads by a person |
| 5 | Publish accuracy numbers | Yes, under the §6 rules, with design partners' written opt-in |
| 6 | External agents defaults | MCP server on for paid plans with read-only scope by default; A2A off by default, enabled per party after verification |
| 7 | Disclosure on automatic messages | A short "sent automatically by <company>'s system" line on `act_then_tell` messages and A2A replies; counsel to check the EU AI Act transparency duty (Art. 50) for EU cells |
| 8 | Who accepts pack change proposals | The owner plus one paid advisor per region (customs broker or trade lawyer), named per pack |
| 9 | Golden sets from customer corrections | Opt-in clause in design-partner agreements; anonymised; kept outside the repository |
| 10 | Model providers' data terms | Zero-data-retention agreements with each LLM and STT provider before real customer data flows |

## 15. Consequences

- **What gets added.** Desks add three tables, a gateway and one decision action type
  (`apply_record_change`). The one-writer rule and "an approval ends a run" are unchanged.
- **Autonomy becomes slower to grant and faster to withdraw.** An owner can no longer raise a level
  without measured evidence, and that is intended.
- **Shadow mode doubles model spend** for a workspace while it runs. It is time-boxed per job (default
  60 days) and excluded from billing.
- **New attack surfaces.** The phone channel, the MCP server and A2A add surfaces. AG4 ships a red-team
  suite and `docs/security/agentic-threat-model.md` before any of them is on for a customer.
- **Rejected alternatives:**
  - free-roaming tool-calling desks: injection surface, and token cost without measurable gain on
    predictable back-office steps;
  - one LLM context per shipment kept alive for weeks: state drift, deploy coupling, ADR 0002;
  - LLM-to-LLM desk negotiation: ~15× tokens and shared context;
  - approving by free-text reply: spoofable and ambiguous;
  - AI writing pack data directly: unreviewed legal facts.

## 16. Sources (read 2026-12-02)

- Anthropic, "Building effective agents" (2024-12-19): https://www.anthropic.com/engineering/building-effective-agents
- Anthropic, "Effective harnesses for long-running agents" (2025-11-26): https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- Anthropic, "Harness design for long-running apps" (2026-03-24): https://www.anthropic.com/engineering/harness-design-long-running-apps
- Anthropic, "Scaling Managed Agents" (2026-04-08): https://www.anthropic.com/engineering/managed-agents
- Anthropic, "Effective context engineering for AI agents" (2025-09-29): https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- Anthropic, "Writing effective tools for agents" (2025-09-11): https://www.anthropic.com/engineering/writing-tools-for-agents
- Anthropic, "How we built our multi-agent research system" (2025-06-13): https://www.anthropic.com/engineering/multi-agent-research-system
- Anthropic, "Demystifying evals for AI agents" (2026-01-09): https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents
- Anthropic, prompt-injection defences (2025-11-24): https://www.anthropic.com/research/prompt-injection-defenses
- Claude models and pricing: https://platform.claude.com/docs/en/about-claude/models/overview, https://platform.claude.com/docs/en/about-claude/pricing
- MCP specification 2026-07-28: https://modelcontextprotocol.io/specification/latest; authorization: https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization; security best practices: https://modelcontextprotocol.io/specification/2026-07-28/basic/security_best_practices; MCP joins the Agentic AI Foundation: https://blog.modelcontextprotocol.io/posts/2025-12-09-mcp-joins-agentic-ai-foundation/
- A2A specification v1.0: https://a2a-protocol.org/latest/specification/; A2A and MCP: https://a2a-protocol.org/latest/topics/a2a-and-mcp/; Linux Foundation press (2026-04-09): https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year
- OWASP LLM01:2025 Prompt Injection: https://genai.owasp.org/llmrisk/llm01-prompt-injection/; LLM06:2025 Excessive Agency: https://genai.owasp.org/llmrisk/llm062025-excessive-agency/
- S. Willison, "The lethal trifecta" (2025-06-16): https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/
- Beurer-Kellner et al., "Design Patterns for Securing LLM Agents against Prompt Injections" (2025): https://arxiv.org/abs/2506.08837; Debenedetti et al., CaMeL (2025): https://arxiv.org/abs/2503.18813
- Panickssery, Bowman, Feng, "LLM Evaluators Recognize and Favor Their Own Generations" (2024): https://arxiv.org/abs/2404.13076
- Meta Terms for WhatsApp Business Platform §4.7 (last modified 2026-09-23): https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform; Cloud API interactive messages, service window and media: https://developers.facebook.com/docs/whatsapp/cloud-api/guides/send-messages, https://developers.facebook.com/docs/whatsapp/cloud-api/reference/media
- Speech-to-text options: https://developers.openai.com/api/docs/guides/speech-to-text, https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3, https://elevenlabs.io/docs/capabilities/speech-to-text
