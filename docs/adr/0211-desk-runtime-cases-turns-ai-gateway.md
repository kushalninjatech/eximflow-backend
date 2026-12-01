# 0211 · Desk runtime: cases, turns, the AI gateway and `apply_record_change`

- Status: accepted (wave AG1, `desk-runtime`)
- Date: 2026-12-02
- Implements: ADR 0210 §4 (desks, turns, one writer kept) and §4.5 (switches, budgets), plan
  `docs/plans/AI-agentic.md` §9 AG1.1 and N1
- Amends: ADR 0026 (a new internal decision action, `apply_record_change`, that no policy can
  make automatic yet), ADR 0022 (timer kind `desk.wake`)
- Migration: `0120_desk_runtime` (revision `0120`, down `0057`)
- Verified against: redis-py 8.2.0 as installed (`Redis.set(nx=, px=)`, `getdel`, `eval`),
  exercised against Redis 7.4 in `tests/integration/desks/test_redis_locks.py`. No provider API
  is used directly: the selector goes through `ModelRouter`.

## Context

ADR 0210 decided that desks are workflows with a model *selection* step, that a long-running
shipment AI is a long-lived case with short, stateless turns, and that desks never write
records: they submit allow-listed commands through an AI gateway or propose approvals. AG1.1
builds that runtime with no real desk (AG2 adds the four desks), so it must be complete and
testable on its own, and expose clean seams for the other AG1 work running in parallel
(shadow mode, autonomy gates, metering, router extensions, evals v2).

## Decision

### 1. Data

- `desk_cases` (tenant, RLS): one row per desk × record (`UNIQUE (tenant_id, desk, subject_type,
  subject_id)`). `status` `active|paused|closed`; `open_items` (the last plan, which is also the
  "Next steps" a person sees); `next_wake_at`; `last_turn_*`, `turn_count`; `budget_usd_month`
  (NUMERIC(18,4), default USD 0.50); `paused_at/by`, `pause_reason`, `closed_at`; `version`.
  `desk` is a CHECK over `DeskKey` (the four desks of ADR 0210 §4.1); `subject_type` takes the
  record kinds `file_links` allows when the migration runs.
- `desk_case_links` (tenant, RLS): records whose events wake a case (`subject`, `linked`,
  `handoff`). `subject_type` is format-checked only: linked records include kinds with events but
  no record-framework entry.
- `desk_turns` (tenant, RLS, monthly range partitions on `created_at` with a DEFAULT partition and
  `ensure_desk_turn_partitions`, called by maintenance like the other partition functions):
  written once when a turn ends — trigger and its reference, status and reason, the snapshot
  hash and record versions, items, candidates, selection and its source, per-candidate results,
  `ai_run_id`, `cost_usd`, start and finish. Never updated.
- `approvals.desk_case_id` (FK) and `desk_turn_id` (no FK: partitioned), with a CHECK that a turn
  id comes with its case.

### 2. The `Desk` contract and registry

`app/ai/desks/base.py`: a desk subclasses `Desk` and sets `key`, `feature` (its AI switch),
`automation` (its approvals' automation key), `subject_type`, `selector_task`, `commands` (the
gateway commands it may submit), `jobs` (tasks it may start), `ask_command`, and the event types
it `opens_on` and `wakes_on`. It implements `snapshot` (one read transaction; repositories via
the scope), `open_items` and `candidates` (pure), and optionally `links` and `done`.
`app/ai/desks/registry.py` holds the desks of the build; **AG1 registers none**, so in production
nothing opens a case until AG2. Tests register a test-only `ProbeDesk` (`tests/desk_support.py`).

### 3. Snapshots carry no outside text

`Snapshot.facts` are typed values with a `Provenance`. A fact whose provenance is a model's or
another company's (`external_system`, `ai_trusted_input`, `ai_untrusted_input`) may carry strings
only as **codes**: `^[A-Za-z0-9][A-Za-z0-9._:/#+-]{0,63}$` — no whitespace, so not even a short
sentence rides in (property-tested). Names (vessels, parties) enter as master data or not at all;
the selector doesn't need them. The hash covers facts and versions, not the time taken. The
selector input is capped at 32k characters (~8k tokens); over it the turn works in default order.

### 4. Candidates and selection

- Candidates (`StartJob`, `SubmitCommand`, `ProposeApproval`, `AskPerson`, `Wait`) are built by
  code with ids derived from item, kind and parameters (`<item>:<kind>:<12 hex>`), stable across
  turns. Executed candidates use the dedupe key `desk:<case_id>:<candidate_id>`, so a re-run is a
  no-op (task dedupe keys, approval dedupe keys).
- When no item has more than one candidate, every item's first candidate runs in default order
  (priority, deadline, desk order) and **no model is called**.
- Otherwise the desk's `selector_task` (structured, output `desk_selection.v1` = `DeskSelection`:
  `selected[{candidate_id, defer_until?, reason_code}]`, `note` ≤ 500) is asked through
  `ModelRouter`. Its answer is checked in code before anything runs: an id not offered, the same
  id twice, two candidates for one item, or a deferral past the item's deadline make the turn
  `needs_review` with nothing executed. (`needs_review` is a turn status added to ADR 0210's list.)
  A deferral in the past means "now".
- The per-call `Literal` schema of ids is the router-ext engineer's helper (AG1.5).
  `ModelDeskSelector` validates ids in code either way; once the router accepts per-call output
  types, the selector passes the `Literal` model and keeps the code check as defence in depth.

### 5. A turn

`DeskRuntime.run_turn` (app/ai/desks/runtime.py):

1. **Plan** in one short transaction: case active, desk registered, switch on, daily cap not
   reached; snapshot, links, items, candidates (`check_plan`).
2. **Select** with **no transaction open** (asserted against `pg_stat_activity` in the tests).
3. **Execute and record** in one transaction with the case row locked: re-check status and
   switch; run the choices through the gates inside one savepoint; append the turn; update the
   case (open items, next wake, last turn, version); emit `desk.turn.completed` (on `/stream`).
   A `StaleRecordError` from any command rolls back everything the turn did; the turn is
   recorded `stale` and the runner re-plans at once from a fresh snapshot (at most twice, then
   the case wakes after the coalescing window).
4. A desk whose planning raises gets a `failed` turn recorded in a fresh transaction.

Next wake = the earliest future item deadline, deferral or `Wait.until` (a deferred selector call
adds `now + retry_after`). A case whose desk reports `done` closes and its wakes are cancelled.

### 6. The AI gateway

`app/services/ai_gateway.py`. `AIGateway.submit(actor, command, args, versions, allowed,
dedupe_key)`:

- a command not registered, or not in the desk's `commands`, is refused with **403
  `ai_command_not_allowed`**; the refusal is audited (subject `ai_command`) before raising;
- arguments are validated by the command's model; the command runs in a savepoint;
- `VersionBook` holds the versions the snapshot read; every shipment command applies with
  `expected_version` and advances the book after a write, so a turn's writes see consecutive
  versions; a mismatch is `StaleRecordError` (409 `stale_record`);
- AI actors write with `TenantContext(actor_type=ai, request_id="ai:<desk>_desk:<case>:<turn>")`:
  audit and events say which desk, case and turn. A desk's own writes don't wake its own case.

Registered commands (the four `ShipmentProposal` kinds of ADR 0210 §4.4): `shipment.task_add`
(source `ai`, dedupe key required), `shipment.task_update` (only tasks whose dedupe key carries
this case), `shipment.risk_refresh`, `shipment.requirements_refresh`; and `desk.handoff`
(ADR 0210 §4.3), which writes a `desk.handoff` event on the record naming the target desk: only
that desk acts on it, opening its case when the record is its kind and waking its cases linked
to the record (trigger `handoff`). A desk can't hand off to itself; a target that is switched off
does nothing. Modules register more with `commands.register(AICommand(...))`.

Approvals a desk proposes carry the selector's `ai_run_id` when a model chose (none in default
order), its case and turn ids, and the dedupe key `desk:<case>:<candidate>`.

### 7. `apply_record_change`

- A decision, applied internally (`applies_internally`), not a message. Any record change AI
  read or worked out besides the four commands is proposed as one.
- **Never automatic in v1.** It is not in `NEVER_AUTOMATIC` (so the database CHECK doesn't
  freeze it and ADR 0213's gates can open a path later), but it is in `PERSON_ONLY`:
  `decide_route` always asks (`never_automatic` reason) and `policy_violation` refuses any level
  above `always_ask`. It is applied as the approving person, so an automatic route would have
  no one to apply it as.
- Payload (`app/schemas/record_change.py`): `record {type, id, expected_version}`, `change` (the
  record's typed proposal), `evidence[]` (≥ 1: document/message/tracking event/record, page,
  short quote — hard rule 5), display `lines[]`.
- `RecordChangeApplier` (an `ApprovalApplier`) dispatches by record type. Shipments
  (`ShipmentRecordChanges`) accept only `details_updated` (ETD/ETA only), `schedule_updated`,
  `booking_recorded`, `booking_confirmed`, `booking_updated` (never its status), `cutoff_changed`,
  `container_added`, `container_updated`, `milestone_recorded`: nothing that deletes, archives,
  cancels, waives or moves a status track, nothing a buyer agreed to (ADR 0210 §11 items 4, 6).
  The approver needs `trade:write` as well as `approvals:decide`. Applied through
  `ShipmentCoordinator` at `expected_version`; a record changed since is **409
  `record_changed`**, the approval stays pending (reject it; the desk, woken by the change,
  proposes again at the new version if still needed). Rejecting changes nothing.
- Until AG2 adds the desk automation keys, `live_tracking` may propose it (carrier data that
  changes a typed record), as Purser may propose anything.

### 8. Wakes, coalescing, single flight

- **Events.** An in-transaction event hook (ADR 0076 mechanism) subscribes to exactly the event
  types registered desks name. An `opens_on` event opens the desk's case on its record (once;
  `INSERT … ON CONFLICT DO NOTHING`) when the switch is on; a `wakes_on` event on any linked record
  wakes active cases. Both happen in the writer's transaction.
- **Coalescing.** A wake is a `desk.wake` timer due after the 60 s window. Asking again moves a
  pending wake *earlier, never later*: `UPDATE … SET due_at = LEAST(due_at, :at) WHERE pending
  RETURNING`, else insert. The UPDATE locks the timer, so the dispatcher (SKIP LOCKED) can't fire
  it under us; if the dispatcher holds it, the UPDATE waits, finds it fired and a new wake is
  inserted — the change that asked is always seen by a turn.
- **Timer handler.** In the dispatcher's transaction it only checks (case active, desk
  registered, switch on) and enqueues `eximflow.desks.turn` (queue `ai_fast`) after commit.
- **Single flight.** The task's `DeskTurnRunner` holds `desk:case:<tenant>:<case>` (Redis
  `SET NX PX`, released by a token-checked script, TTL 300 s). A second trigger while it runs sets
  a re-run flag; the holder runs one more turn. The lock store is a port
  (`app/clients/locks`, Redis and in-memory); unreachable → the task retries later and never runs
  unlocked. The key carries the tenant (hard rule 1).

### 9. Budgets and caps

Per call: the selector task's `cost_ceiling_usd`. Per turn: the ceiling must be ≤ USD 0.10. Per
case per month: the sum of `desk_turns.cost_usd` this month plus the ceiling must fit
`budget_usd_month`. Over any of these, or without a selector task, the turn runs in default order
without a model (`status_reason` says why). At most 12 turns that ran (not `skipped`) per case per
UTC day; the first turn over the cap is recorded `skipped` (`daily_cap`) and the case wakes at the
next UTC midnight. The tenant daily budget (ADR 0013) still applies inside the router.

### 10. Switches and the manual twin

Each desk has its own feature key. Off: no case opens, timers spend themselves without a turn,
events don't wake, `POST /desk-cases/{id}/wake` is 409 `ai_feature_disabled`, the router's
backstop refuses a selector call, and cases opened earlier stay readable (with `ai_enabled:
false`). Pause/resume are a person's controls and work with AI off. The plan itself (open items)
is the manual twin's "Next steps"; AG2 serves it without a case through `…/next-steps`.

### 11. API (screens AI-10 "Next steps", AI-11 "Desk case")

`GET /desk-cases` (filters `desk`, `subject_type`, `subject_id`, `status`; cursor pages; only
record kinds the member may read), `GET /desk-cases/{case_id}` (ETag), `GET …/turns` (newest
first), `POST …/pause` (`If-Match` optional, cancels wakes), `POST …/resume` (asks for a turn
now), `POST …/wake` (202, asks for a turn now). Reads need the record kind's read permission
(403 otherwise); steering needs its write permission. Another workspace's case is 404 (RLS).

### 12. Interfaces for the rest of AG1

- **shadow-mode (AG1.2):** a dry-run sink belongs in `DeskRuntime._run_choices` (one call site
  per candidate kind); the turn already records candidates, selection and results.
- **autonomy-gates (AG1.3):** `DeskRuntime._proposal` builds every desk `ProposalCreate`; pass
  `trigger_provenance = candidate.trigger_provenance` and `content_provenance` there once the
  columns exist. Until then a candidate triggered by `ai_untrusted_input` gets the
  `untrusted_context` risk flag (always a person). `PERSON_ONLY` is the guard to fold into GATES.
- **ai-metering (AG1.4):** `ai_managed_records` = records with a `desk_cases` row active on a
  day of the month; `desk.turn.completed` events carry desk, record and status.
- **router-ext (AG1.5):** per-call `Literal` output type in `ModelDeskSelector.select`.
- **evals-v2 (AG1.6):** drive `DeskRuntime.run_turn` (or `DeskTurnRunner.run`) with a desk and a
  scripted `FakeLLMProvider`; `tests/desk_support.py` shows the pattern.

## Consequences

- Three tables, one timer kind, one Celery task, one lock port, one action type, five gateway
  commands and six routes.
  The one-writer rule is unchanged: AI writes to shipments only through the coordinator, at the
  version it read.
- A desk is cheap when nothing needs judging (no model call) and bounded when something does
  (one structured call per turn, capped per call, turn, case-month and day).
- `PERSON_ONLY` duplicates, in code only, what ADR 0213's "no gate, no automation" rule will
  enforce; the two should merge when gates land.

## TODO(verify)

- None for this runtime's own code. The desks' selector prompts and `desk_plan_<desk>` model lines
  are AG2's; real-model selector evals need two model families (plan §7).
