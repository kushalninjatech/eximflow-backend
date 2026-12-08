# 0456 · AG2: desk, draft and report-question switches, desk automation keys, AI helper logs

- Status: accepted
- Date: 2026-12-07
- Extends: ADR 0080 (AI feature switches), ADR 0210 (agentic architecture: §4.1, §4.5, §13),
  ADR 0212 (shadow mode)
- Screens: AI-06 / SET-01 (AI switches), AI-02…AI-05 (automations) · Ticket: #64 (epic E05)
- Replaces the ids the plan reserved (ADRs 0215, 0216) and the ones the old ticket body named
  (0265, 0266): every AG2 ticket appends to this ADR.

## Context

Wave AG2 builds four desks (#80–#83), their overview (#67), "Draft with AI" on every editor (#94)
and questions answered as reports (#99). They run in parallel, and all of them need the same shared
contract first: AI switch keys with deployment flags and manual-twin copy, desk automation keys
with their allowed actions, the CHECK lists in the database that mirror both, and the two log
tables the helpers write. Putting that contract in one migration and one ADR keeps the parallel
tickets off the shared CHECK lists, enums and copy. Nothing user-visible runs after this change:
no desk is registered and no endpoint exists; the AI settings screen lists six more switches.

## Decision

1. **Six AI switches** (`AIFeature`): `documentation_desk`, `logistics_desk`,
   `collections_desk`, `sales_desk`, `form_drafts` ("Draft with AI", `POST /ai/drafts`) and
   `report_questions` ("Questions answered as reports", `POST /reports/ask`).
   - Each has a deployment flag, default on: `AI_DOCUMENTATION_DESK_ENABLED`,
     `AI_LOGISTICS_DESK_ENABLED`, `AI_COLLECTIONS_DESK_ENABLED`, `AI_SALES_DESK_ENABLED`,
     `AI_FORM_DRAFTS_ENABLED`, `AI_REPORT_QUESTIONS_ENABLED` (ADR 0080: all four switches on the
     path must be on).
   - Manual twins (hard rule 12, ADR 0210 §13): each desk → "Work from the Next steps list on the
     record and take each action yourself."; `form_drafts` → "Fill in the form by hand.";
     `report_questions` → "Open the report and set its filters yourself." Turning any of them off
     changes nothing for existing features.
   - **Shadow support: none of the six yet.** ADR 0210 §4.5 gives each desk `off|shadow|on`,
     but no desk shadow run exists (no desk `ShadowJob`, no dry-run path in the desk runtime), so
     a desk in shadow would record nothing. The desks stay out of `SHADOW_FEATURES` until a
     desk-runtime shadow ticket adds their `ShadowJob`s and joins them then. `form_drafts` and
     `report_questions` never join: they are on-demand helpers a person clicks, with nothing to
     measure in the background. `PUT /ai/features/{key}` with `mode: shadow` for any of the six is
     409 `ai_shadow_unsupported`, and a deployment in shadow (`AI_DEFAULT_MODE=shadow`) reports
     them `off` with reason `shadow_unsupported`. (Revised by the orchestrator on #64: the ticket
     first had the desks join `SHADOW_FEATURES`.)
   - The six keys leave `evals/gates.yaml` `planned_features`.
2. **Four desk automation keys** (`AutomationKey`, same values as the switches) and what each may
   propose (`AUTOMATION_ACTIONS`, ADR 0210 §4.1):

   | Key | Allowed action types |
   |---|---|
   | `documentation_desk` | `request_amendment`, `send_document`, `send_message`, `send_reminder`, `finalize_document`, `apply_record_change`, `government_filing` |
   | `logistics_desk` | `send_reminder`, `send_message`, `submit_shipping_instructions`, `send_buyer_update`, `select_freight_quote`, `apply_record_change` |
   | `collections_desk` | `send_payment_reminder`, `request_amendment`, `send_message` |
   | `sales_desk` | `send_message`, `send_reminder`, `send_document` |

   `submit_booking_request` does not exist yet; AG4's wave base (#138) creates it and appends it to
   `logistics_desk`. `government_filing` stays `NEVER_AUTOMATIC`: from the Documentation desk it is
   always a proposal a person approves. `NEVER_AUTOMATIC` and `PERSON_ONLY` are unchanged.
3. **Database (migration 0588).** `ck_ai_feature_settings_feature_valid`,
   `ck_approvals_automation_valid` and `ck_autonomy_policies_automation_valid` are extended from
   the values the database allows at upgrade time (as migration 0120); the downgrade deletes the
   rows that use an added value and removes only those values. Two tenant tables with forced RLS:
   - `ai_drafts`: one row per "Draft with AI" offer. `user_id` (FK users, SET NULL), `kind`
     varchar(40), `subject_type` varchar(40) / `subject_id` uuid (both or neither), `ai_run_id`,
     `status` `offered|saved|discarded` (default `offered`; `decided_at` set exactly when not
     `offered`), `fields_offered` ≥ 0, `fields_kept`, `fields_changed` (kept + changed ≤ offered).
     Indexes `(tenant_id, created_at)` and `(tenant_id, kind, created_at)`.
   - `report_question_runs`: one row per question asked. `user_id` (FK users, SET NULL),
     `question` text (1–500 characters), `report_key` varchar(40) (null when no report answers),
     `query` jsonb `{filters, group_by, sort}` (default `{}`), `explanation`, `confidence`
     numeric(5,4) in [0, 1], `ai_run_id`, `status` `answered|unsupported|failed`. Index
     `(tenant_id, created_at)`.
   - **No CHECK on `ai_drafts.subject_type` or `report_question_runs.report_key`**: subject kinds
     and report keys grow by migration elsewhere (migration 0461; "a new report needs a
     migration"), and a CHECK here would silently fall behind. Code validates them (`SubjectType`,
     the report catalogue) in #94 and #99.
   - **`ai_run_id` carries no foreign key**: `ai_runs` is partitioned (as `desk_turns.ai_run_id`,
     migration 0120).
   - Status enums live in `app/core/ai_assist_constants.py` (`AIDraftStatus`,
     `ReportQuestionStatus`); the models use `enum_check` so their metadata matches the migration.

## Desks: items, candidates and handoffs

## Draft with AI

## Questions answered as reports

`POST /reports/ask {question}` (#99) answers a question with the report query that answers it:
a catalogue report key, filters, group-by, sort, a one-line explanation, a confidence and up to
three alternatives. It returns no report data and runs no report SQL; the member opens, edits or
saves the query in the existing viewer. The path follows the frontend (`/reports/ask`), not the
plan's `/ai/report-questions`. Decisions:

1. **No `GET /reports/{key}/schema` route.** `GET /reports` already publishes each report's
   filters, group-bys and sortable columns, narrowed to the caller's role and pack.
2. **The planner is offered only what the caller can use**: reports that pass `may_open` and
   `available`, each as `visible(resolve(report, terms), visibility)` (`ReportService.
   question_context`). `report_key` and `alternatives[].report_key` are narrowed per call with
   `narrow_choices`, so a key that was not offered fails validation in the router. With nothing
   offered the answer is `unsupported` and the model is not called.
3. **Id-typed filters (party, product, shipment, user) are never offered**: the model cannot know
   record ids. Names go through the report's `q` text filter. Resolving names to ids is out of
   scope.
4. **The question goes to the model as an untrusted data block**, although the member typed it.
   The catalogue and today's date are trusted text built by code.
5. **Items are refused one by one.** Each filter, the group-by and the sort is validated alone with
   the report's own `parse_filters` / `parse_group` / `parse_sort`; a refused item is dropped and
   listed in `dropped` with a reason code (`not_offered`, `duplicate`, `invalid_filter`,
   `unknown_filter`, `unknown_group`, `unknown_sort`, `not_a_number_filter`). The rest stands.
   Numbers are always refused: no catalogue filter takes one, and `60` arrives from the model as
   `60.0`, so money is never compared as a float (booleans are checked before numbers). The
   report's `default_filters` are not applied; the viewer applies them when it runs the query.
6. **Confidence comes from the validator**: `1.0` when everything the model proposed was kept and
   there are no alternatives, `0.75` with alternatives and nothing dropped, `0.5` when anything
   was dropped, `0.0` for `unsupported` and `failed`. Stored as `numeric(5,4)` (NULL for
   `failed`), returned as a JSON number.
7. **A model failure is a 200 with `status: "failed"`**, so the log row survives and the screen
   shows the manual way. `ai_run_id` is set when the router returns a run.
8. **No audit row, no event, no `Idempotency-Key`, no `If-Match`.** `report_question_runs` is an
   AI usage log like `ai_runs`; nothing in the business records changes.
9. **Permission**: `trade:read`, checked before `require_ai(AIFeature.REPORT_QUESTIONS)`. There is
   no shadow mode: off or shadow answers 409 `ai_feature_disabled`. The manual twin (`GET
   /reports/{key}?filters=...`) keeps working with the switch off.

## Consequences

- No desk is registered and no route exists after this ticket; the AI switches screen lists six
  more switches and the automations screens four more keys (readiness and policies work for them).
- Later wave bases (#108, #138, #179) edit the same enums and CHECK lists and chain their
  migrations after 0588.
- Desk tickets (#80–#83), #94 and #99 append their decisions to the three sections above.
