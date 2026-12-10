# 0080 · AI feature switches and manual twins

- Status: accepted
- Date: 2026-12-01
- Replaces: CORE_PRODUCT_CHECKLIST §8 D6 ("pause AI until C3") with the owner's decision: AI stays
  built, and every AI feature can be turned on or off. Implements D7 (hard rule 12).
- Builds on: ADR 0013 (model router), 0026 (approvals), 0049 (Smart inbox), 0046–0047 (Document
  reading and check), 0053 (drafting assist), 0054 (Follow-ups), 0056–0057 (tracking), 0044
  (collections), 0058–0062 (Purser, memory, skills)

## Context

The core product (C0–C7) must work end to end with AI switched off, and the AI layer must be
switchable per feature, per deployment and per workspace. Before this, only the drafting assist had
a switch (`COMPOSE_AI_ASSIST`); every other AI step ran whenever a provider key existed.

## Decision

1. **Switches.** `AI_ENABLED` (master, default `true`) plus one per feature,
   `AI_<FEATURE>_ENABLED`:

   | Key | What runs | Default |
   |---|---|---|
   | `smart_inbox` | intake classification, linking, translation, RFQ analysis, reply drafts, commitments, product index | on |
   | `document_reading` | extraction (type, fields, second opinion) | on |
   | `document_check` | the Document check's AI review (name/address equivalence) and its correction drafts | on |
   | `document_drafting` | "Draft with AI" in document generation | **off** (ADR 0053; `COMPOSE_AI_ASSIST` still read as an alias) |
   | `follow_ups` | follow-up steps on timers (cut-off chasers, missing documents, promises) | on |
   | `freight_quotes` | reading a forwarder's reply into a quote | on |
   | `live_tracking` | applying tracking to shipments: milestones, ETA, alerts, buyer updates, recovery plans, free-time tasks, AI wording of recovery options | on |
   | `collections` | automatic payment reminders, broker amendment requests, payment advice reading | on |
   | `purser` | the chat assistant | on |
   | `memory` | nightly learning and consolidation, learned facts in Purser's prompt and tools | on |
   | `skills` | skill evaluation, skills in Purser conversations | on |
   | `import_mapping` | AI column mapping for imports (found by the audit below; not in the owner's list) | on |

2. **Effective state** = deployment switch AND workspace switch:
   `AI_ENABLED ∧ AI_<F>_ENABLED ∧ workspace "all" ∧ workspace <F>`. A workspace can turn a
   feature off, never on beyond the deployment. Workspace switches live in `ai_feature_settings`
   (tenant RLS, one row per key set; no row = inherit), migration 0043. `app/core/ai_features.py`
   decides (pure) and reports *why* (`ai_off_for_deployment`, `feature_off_for_deployment`,
   `ai_off_for_workspace`, `feature_off_for_workspace`).
3. **API.** `GET /ai/features` (any member): the workspace switch and every feature with
   `enabled`, `reason`, `reason_label`, `deployment_enabled`, `workspace_enabled`, `can_enable` and
   `manual` (what to do by hand). `PUT /ai/features/{key}` (`settings:manage`, owner/admin) with
   `{enabled}`; `key` is a feature or `all`. Turning on what the deployment has off is 409
   `ai_feature_unavailable`. Every change is audited and emits `ai_feature.changed`.
4. **Enforcement, three layers:**
   - *Endpoints that only make sense with AI* depend on `require_ai(feature)` and answer
     **409 problem+json with `details.code = "ai_feature_disabled"`**, the feature and the reason:
     `POST /documents/{id}/extract`, `POST /shipments/{id}/ai-check`,
     `POST /inbox/threads/{id}/draft-reply`, `POST /orders/requirements/{id}/analyse`,
     `POST /inbox/messages/{id}/suggest-payment`, `POST /freight-quotes/{id}/parse-reply`,
     `POST /purser/conversations`, `POST /purser/conversations/{id}/messages`,
     `POST /skills/{id}/versions/{n}/evaluate`. Permission checks run first (a viewer gets 403).
     Reads of what AI produced earlier (analyses, extraction runs, Purser history, memory) stay
     readable.
   - *Workers and timers skip the AI step and keep the manual path*: an inbound email is stored
     and shown but not queued for analysis (ingest) and not analysed (intake); an uploaded document
     is stored and rendered but not queued for reading, and a queued run is closed `skipped`
     (`reason = ai_feature_disabled`); the automatic Document check runs its deterministic checks
     only; Follow-ups, collection reminders, broker amendment requests, tracking automations,
     free-time and exception follow-up timers and the nightly memory jobs propose nothing. The
     overdue flag on an invoice and the cut-off reminder task (both deterministic) still happen.
   - *Embeddings count as model calls*: with Smart inbox off products are not indexed; with
     Memory off a fact a person confirms is kept in Postgres but not embedded (`indexed_at` stays
     null) until the nightly consolidation runs with the feature back on.
   - *The model router refuses* a task whose feature is off (`tasks.yaml` maps every task to a
     feature; `AIRunService` is the router's `FeatureGate`). It raises `AIFeatureDisabledError`
     before any `ai_runs` row or provider call, so a missed check fails loudly instead of calling a
     model. Routers built directly in tests have no gate.
5. **Automations never propose while their feature is off.** Proposals a *person* starts (a reply
   they asked for, a correction request from a mismatch, a reminder drafted from an invoice, a
   freight RFQ) still go through Approvals: that is the manual path, not an automation.
6. **Turning a feature back on does not back-fill.** Messages, documents and steps skipped while it
   was off stay as they were; a person re-runs one record at a time (`POST /documents/{id}/extract`,
   `POST /orders/requirements/{id}/analyse`, `POST /shipments/{id}/ai-check`). Product vectors
   can be rebuilt with `scripts/rebuild_vectors.py`.

## Manual twins (audit, 2026-12-01)

| Feature | Manual twin | Status |
|---|---|---|
| Smart inbox | message stored and shown (`GET /inbox/threads…`); link by hand `POST /inbox/threads/{id}/link`; enquiry by hand `POST/PATCH /orders/requirements` | exists |
| Smart inbox | reply by hand (`POST /inbox/threads/{id}/replies`), save an attachment to a record (`POST /inbox/messages/{id}/attachments/{aid}/save`), mark read/assign (`PATCH /inbox/threads/{id}`) | **gap** (API_PLAN §13, `new`) |
| Document reading | document stored and rendered; fields entered/confirmed by hand `PATCH /documents/{id}/fields/{key}`, `POST …/confirm`; type at upload (`document_type_code`) | exists |
| Document reading | change a document's type/number/date after upload (`PATCH /documents/{id}`) | **gap** (§10, `new`) |
| Document check | `POST /shipments/{id}/check-runs`, accept/dismiss each finding, `POST /discrepancies/{id}/request-correction` | exists |
| Document drafting | generate from a chosen template (`POST /documents/generate` with `template`) | exists; editing generated data by hand (`GET/PUT /documents/{id}/data`) is a **gap** (§10) |
| Follow-ups | snooze/stop follow-ups; send a chaser by hand | **gap**: no outbound composer (`POST /messages`, §13) |
| Freight quotes | enter the quote by hand `PUT /freight-quotes/{id}`; compare/select as usual | exists |
| Live tracking | events still shown (`GET /shipments/{id}/tracking`); milestones `POST /shipments/{id}/milestones`; ETA/ETD `PATCH /shipments/{id}`; recovery options with template wording | exists; buyer update by hand needs `POST /messages` (**gap**) |
| Collections | `POST /invoices/{id}/reminders` (template wording); `POST /payments`; overdue flag still set | exists; broker amendment request by hand needs `POST /messages` (**gap**) |
| Purser | every screen | exists |
| Memory | confirm/reject what was learned; nothing new learned | exists; adding a fact by hand (`POST /memory`) is a **gap** (party terms fields cover language/Incoterm, §3 `change`) |
| Skills | Purser without skills | n/a |
| Import mapping | map every column in `POST /imports/{id}/confirm-mapping` | exists |

## Consequences

- With `AI_ENABLED=false` the product calls no model, writes no `ai_runs`, and proposes nothing
  on its own; tests assert this with the fake provider's call log.
- The router does one indexed read per run for the workspace switches (none when the deployment
  has the feature off).
- A new AI task must name its feature in `tasks.yaml` (the config refuses one without), and a new
  AI endpoint depends on `require_ai`. A new feature key needs a migration for the CHECK
  constraint on `ai_feature_settings.feature`.
- `COMPOSE_AI_ASSIST` is deprecated in favour of `AI_DOCUMENT_DRAFTING_ENABLED`.

## Amendment (ADR 0214, 2026-12-02): `allowance_exhausted`

A fifth reason, after the four switch reasons: a feature whose AI meter has used up a `pause`
allowance this month is off with reason `allowance_exhausted` (label "Paused: this month's AI
allowance is used up."). Every layer above applies it unchanged (`require_ai` 409, worker and
timer gates, the router backstop, `GET /ai/features`); manual twins carry on, and it clears when
the month ends or the allowance changes. See ADR 0214 §4.

## Amendment (#179, 2026-12-10): compliance assistance and AI suggestions

A new feature row (migration 0324 widens the `ai_feature_settings.feature` CHECK):

| Feature | What runs | Manual twin |
|---|---|---|
| `compliance_assist` (`AI_COMPLIANCE_ASSIST_ENABLED`, default on) | HS/ECCN suggestions, screening hit explanations, FTA origin fill, licence reading, duplicate-party explanations (the AG5 compliance twins) | choose the code and clear the hit by hand |

- **Suggestions, never answers.** The twins of P1/P2 modules write what they propose to
  `ai_suggestions` (subject, optional field, suggested value, non-empty evidence, confidence,
  AI run, job), never to the record. Statuses are `open | accepted | dismissed | superseded`:
  there is no "clear" or "final" status, so no compliance outcome (screening, export control) is
  ever decided by AI. A person accepts (`POST /ai/suggestions/{ai_suggestion_id}/accept`: the
  applier the twin registered for the subject type writes the value in the same transaction,
  taking the record's `If-Match` where it is versioned) or dismisses with an optional reason
  (`…/dismiss`). Deciding is itself the manual path, so these routes are not AI-gated. A newer
  suggestion for the same record and field supersedes an open one.
- **Evidence.** Every item names its source (`source_id`, optional `source_type`) and a verbatim
  `quote`, a `locator` (page, bounding box, field, list entry) or both; the service refuses a
  suggestion without one (422 `ai_suggestion_evidence_required` / `ai_suggestion_evidence_invalid`).
- **Permissions per subject type.** The twin registers, with its applier, the permission that
  decides and the one that reads (`register_applier(subject_type, applier, decide=, read=)`):
  finance subjects `finance:write` / `finance:read`, screening `screening:decide`, and so on. A
  subject type without a registration uses the subject registry's write/read permissions
  (`app/core/subjects.py`), else `trade:write` / `trade:read`. Lists hold only the subject types
  the caller may read; a suggestion the caller can't read is 404, one they can't decide is 403.
- **Appliers go through the owning service.** An applier calls the owning module's normal service
  method for the change (the one the record's own endpoint uses), so approvals, the outbox,
  entity scope, audit and `If-Match` apply exactly as for a person's edit. It never writes models
  or tables directly.
- **Shadow.** `compliance_assist` can run in shadow; it joins `SHADOW_FEATURES` with its first
  twin's `ShadowJob`, as the desks do (until then a shadow mode resolves to off,
  `shadow_unsupported`).
- **Document types the twins read** are registry rows (migration 0324), received only: SPEC,
  PRODUCT_CERT, KYC_ID, KYC_REGISTRATION, KYC_ADDRESS, SUPPLIER_BILL, VENDOR_BILL,
  DEAL_CONFIRMATION, GUARANTEE, INSURER_LIMIT, BANK_DISCREPANCY (COA and SDS existed), and
  pack-scoped `BOE_<pack>`, `CUSTOMS_DRAFT_<pack>`, `PROCEEDS_CERT_<pack>` with the pack in
  `pack_code` (IN, AE, EU now; other packs add theirs with their twins).


## Amendment (#709, 2026-12-10): `credits_exhausted` and `credits_cap_reached`

Two more pause reasons from AI credits (ADR 0702, ADR 0760), for the features in
`CREDIT_PAUSABLE` (every feature a meter pauses, less the free ones such as `onboarding_import`):

- **`credits_exhausted`** (label "Paused: AI credits used up"): the balance is 0 and the
  workspace's effective credit policy says `at_zero = pause`. In the default
  `continue_and_alert` mode AI carries on at 0 and this reason never appears.
- **`credits_cap_reached`** (label "Paused: AI use reached the monthly safety limit"): the
  cycle's usage (charged + unfunded) reached the runaway cap, whatever the at-zero mode.

Order in `decide()`: deployment and workspace switches → shadow → `credits_exhausted` →
`credits_cap_reached` → `allowance_exhausted` → on. Shadow is never paused (it records no usage).
Every layer applies them like `allowance_exhausted` (`require_ai` 409 `ai_feature_disabled`, the
worker and timer gates, the router backstop, `GET /ai/features`); an automatic action waits in
Approvals with route reason `allowance_exhausted` (no new route reason). Both are read live and
clear on the next request after a top-up, a policy change or a new cycle. They are new API values
of `FeatureReason`: the frontend must handle them (wording, #264).
