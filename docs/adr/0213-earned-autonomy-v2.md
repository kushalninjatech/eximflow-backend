# 0213 · Earned autonomy v2: gates, provenance and readiness (part 1)

- Status: accepted (implements ADR 0210 §5.1, §5.2 and §5.4; AG1.3 `autonomy-gates`, part 1)
- Date: 2026-12-03
- Amends: ADR 0026 and ADR 0062 (earned autonomy v1: a level above `always_ask` now needs a met
  gate), ADR 0211 (`apply_record_change` keeps `PERSON_ONLY` and has no gate)
- Migration: `0122` (down `0461` on this branch; re-chained at merge)
- Issue: kushalninjatech/eximflow-backend#23

## Context

Earned autonomy v1 (ADR 0026, 0062) let a person raise any non-sensitive (action, recipient class)
policy to "act, then tell me", and suggested raises after N clean approvals. Nothing measured whether
the automation was actually good enough, and nothing recorded whether what triggered a proposal or
the words it would send came from outside the company. ADR 0210 §5 decides the gates, provenance
and readiness screen; this ADR records how part 1 builds them. Part 2 (demotion, daily and
workspace caps with the anomaly hold, "report wrong", the digest) is a separate ticket that builds
on these contracts.

## Decision

### 1. Gates in code

- `app/core/autonomy_gates.py` (pure) holds `GATES`, exactly the six rows of ADR 0210 §5.1, keyed
  by (action type, recipient class). **A pair with no gate can never be raised above
  `always_ask`, and `decide_route` never routes it automatically, whatever a stored policy says.**
  NEVER_AUTOMATIC actions and sensitive classes can't have a gate (asserted at import).
- `evaluate_gate(action, class, level, evidence, current_level=, max_auto_per_day=)` checks:
  the level is allowed (row 4 only reaches `act_then_tell` from `ask_if_unsure`); samples
  (shadow comparisons + human decisions of the last 90 days) reach the minimum; the Wilson 95%
  lower bound of (shadow matches + approvals as is) / samples reaches the bound; zero critical
  errors among the last 200 shadow comparisons and the last 200 decided approvals; the job's
  golden-set pass^5 reaches the bar; the policy's `max_auto_per_day` is between 1 and the gate's
  cap. `missing(result)` turns unmet checks into the 409's lines (`samples: 12 of 50`).
- Golden pass^5 comes from `evals/results/latest.json` (`FileGolden`): only a `passed` suite with
  the metric counts; anything else, including "not run", fails the check.
- Shadow evidence counts only the automation's own shadow jobs (`shadow_jobs(automation)`, the
  jobs of its AI feature): one automation never borrows another's comparisons for the same
  action and recipient class (Purser proposes reminders too; desks will in AG2).

### 2. Raising is checked; lowering never is

- `PUT /automations/{key}/policy`: a **raise** above `always_ask` evaluates the gate on this
  workspace's evidence and answers 409 problem+json with `details = {code:
  "autonomy_gate_not_met", action_type, recipient_class, missing: [...]}` when it isn't met
  (`code` sits in `details`, like every other 409 code in this API). Keeping the same level
  re-checks only the policy's own fit (a gate exists and allows the level, cap within the gate).
  Lowering is always allowed.
- "Allow similar" on an approval raises `always_ask` to `ask_if_unsure`, so it runs the same gate
  check before anything is written.
- A raise without an explicit `max_auto_per_day` stores the gate's cap. Every write that sets a
  cap, lowering and `always_ask` included, keeps it between 1 and the gate's cap (a pair with no
  gate takes none).
- `policy_violation` (NEVER_AUTOMATIC, sensitive classes: 400) is unchanged and still runs first.
- `suggest_level` is unchanged: it still suggests by streak, and the gate is checked when a
  person accepts the suggestion (a suggestion for an ungated pair then answers 409).

### 3. Provenance and the v1 wording rule

- `app/core/provenance.py` (pure) holds `Provenance` (moved from `desk_constants`, re-exported
  there), `least_trusted` (no input → untrusted) and `ContentProvenance` (`template`, `ai_text`,
  `ai_text_untrusted_context`, `person`).
- `ProposalCreate` and `approvals` carry `trigger_provenance` and `content_provenance`. Callers
  that don't state them store NULL, and `decide_route` treats unknown as untrusted.
- `decide_route` adds three conditions after the policy's own checks: no gate (or none allowing
  the level) → `no_gate`; an untrusted or unknown trigger the action doesn't allow →
  `untrusted_trigger` (only `send_reminder` sets `tainted_trigger_allowed`); words other than
  `template` (or unknown) → `ai_free_text`. They come after "no policy" and "always ask" so a
  workspace that never allowed anything keeps seeing those reasons.
- `propose` also shows stated provenance as risk flags (`untrusted_trigger`, `ai_free_text`) on
  the approval. It passes `decide_route` the flags it had before adding those, so the route
  reason names the provenance rule; a flag the caller raised itself still routes to a person.
- An unstated trigger fails closed for every action, reminders included:
  `tainted_trigger_allowed` admits an *untrusted* trigger, never an unknown one.
- Existing jobs say where their proposals come from: intake acknowledgements, RFQ clarifying
  questions and quotations `ai_untrusted_input` + `template`; follow-ups `template` with a trigger
  by kind (a commitment read by intake `ai_untrusted_input`; cut-offs and the rule pack's missing
  documents `deterministic`); tracking buyer updates `external_system` + `template`; a person's
  own send `person` + `person`.

### 4. Reason codes and settings

- `RejectRequest.reason_code` (optional for people) is stored as `approvals.reject_reason_code`.
  `wrong_recipient`, `wrong_record`, `wrong_fact` and `wrong_language` are critical and block a
  gate for the next 200 items.
- `approvals.decided_via` exists for the channels of ADR 0210 §7 (NULL until they record it).
- `autonomy_policies` gains `max_auto_per_day`, `demoted_at` and `demoted_reason` (part 2 writes
  the last two on demotion).
- `ai_workspace_settings` (tenant RLS, one row per tenant, versioned) holds the daily cap (default
  100, 1–1000), the anomaly hold, the digest schedule and the desk case budget. Part 2 and
  `GET/PUT /ai/settings` use it; nothing reads it yet.

### 5. Gate reset

Every policy above `always_ask` before migration 0122 was raised without evidence. The migration
lowers each to `always_ask` with `demoted_reason = 'gate_reset'`; a person raises it again through
the gate. The downgrade does not raise them back.

### 6. Readiness

`GET /automations/{key}/readiness` (`TRADE_READ`; 404 for an unknown key) returns one row per
action of the automation × recipient class: the level, the gate (`null` when there is none), the
evidence (samples, lower bound and pass^5 as decimal strings or `null`, critical errors and the
last one), 30-day volume, approve-as-is/edit/reject rates and shadow agreement as rates with Wilson
intervals, rejects by reason code, undo count and up to five recent decisions. Coverage, median
minutes and cost per item are `null` until they are measured. The gate's field names follow the
frontend's `Gate` catalogue type (camelCase). It reads only: no model is called, with AI on or off.
Evidence is read with a fixed number of grouped queries per call, not one per row.

## Consequences

- Automatic routing now needs a gated pair, template wording and a trusted (or allowed) trigger,
  on top of v1's conditions. Callers that say nothing about provenance always reach a person.
- Until the nightly evals write a golden suite for a job (`follow_ups`, `buyer_updates`,
  `payment_reminders`, `shipping_instructions`), no gate can be met for it in production: the
  safe default.
- Tests that set policies above `always_ask` seed synthetic gate evidence first.
