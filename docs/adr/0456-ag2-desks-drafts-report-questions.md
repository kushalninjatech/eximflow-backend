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

- **`tasks.add` (#673).** The `AIGateway` command a desk on an `invoice` or a `requirement` uses to ask a person: args `{subject_type, subject_id, task: {title, detail, due_at, assignee_type=human, assignee_user_id}}`; it adds one task (`source = ai`, `dedupe_key` = the turn's key, no reminder) with the `task.created` audit and event, and returns the task as `ref_id`.
- **Its rules.** Only `invoice` and `requirement` (shipments keep `shipment.task_add`; others 403 `ai_command_not_allowed` `record_type_not_allowed`); the record's version must equal the turn's (`stale_record` 409) and does not change; a repeated dedupe key returns the first task, `changed=False`, before the version check (the record row is locked, so a concurrent repeat waits and finds it); a key already used on another record is refused (403, `dedupe_key_other_record`); another tenant's record is 404; a dedupe key is required.

### Documentation desk (#80)

`app/ai/desks/documentation/` (`DocumentationDesk`, key `documentation`, switch and automation
`documentation_desk`, subject `shipment`, selector `desk_plan_documentation`). Commands:
`shipment.task_add`, `shipment.task_update`, `shipment.requirements_refresh`, `desk.handoff`; no
jobs. Opens on `shipment.created`; wakes on the requirement, transport-document, booking,
cut-off, document and LC events listed in `desk.py` (all verified on dev). Links: the shipment's
LC (`shipments.lc_id`) and its invoices. Done when the shipment is `closed` or `cancelled`.

| Code | Raised when | Deadline | Candidates |
|---|---|---|---|
| `required_doc_missing:<code>` | a required document row is `missing` (not waived, not a transport document or certificate) | the row's `due_at`, else the booking's documents cut-off | ask a person |
| `required_doc_overdue:<code>` | same, deadline passed | same | ask a person; reminder to the forwarder/carrier/supplier (import shipper) contact when one is on file |
| `coo_or_certificate_missing:<code>` | a certificate row (CoO, phyto, health, COA, insurance ...) is `missing` | the row's `due_at`, else the cut-off | ask a person |
| `bl_draft_awaited` | booking `confirmed`, no transport document recorded | documents cut-off | wait until cut-off − 48 h, then a reminder to the forwarder (carrier without one; a person without a contact) |
| `bl_draft_to_check:v<n>` | newest transport document `draft`, no open finding on it | documents cut-off | ask a person ("Check … draft v<n>") |
| `bl_correction_pending:v<n>` | newest transport document `draft` with an open finding on it (`subject_source` `BL_DRAFT`, or the draft's document) | documents cut-off | `request_amendment` to the forwarder's contact (template: each finding's field, the value found and the value our records expect); a person without a contact |
| `bl_final_awaited` | draft approved, not issued | booking ETD (else shipment ETD) + 2 days | wait, then a reminder |
| `consistency_finding_open:<id>` | open finding not on the draft | none | ask a person |
| `lc_presentation_window` | shipment under an LC, transport document issued/released, no live drawing under the LC covers the shipment | `min(shipped + presentation days, expiry)` at 00:00 UTC (shipped = on-board date, else issue date) | ask a person; `send_document` of the bank set when ready |
| `requirements_stale` | the shipment has no required-document rows | now | `shipment.requirements_refresh` |
| `collections_handoff:<invoice id>` | transport document issued, an issued invoice of the shipment not yet handed over | none | `desk.handoff` (invoice → `collections`, reason `bl_issued`) |

Decisions:

1. **Handoff runs once by facts, not by id.** `desk.handoff` has no dedupe key, so the snapshot
   asks `EventRepository.subjects_with` which of the shipment's invoices already have a
   `desk.handoff` from this desk to Collections (no time window); those drop out. All the
   shipment's invoices are read; the five oldest not yet handed over are offered per turn, the
   next ones on the following turn. The handoff is an item so it shows on Next steps; with the
   desk off nobody hands over (Collections picks invoices up on its own).
2. **Bank set folded into the presentation window.** The optional `bank_set_ready` item would
   duplicate the `send_document` proposal; the window offers it when every document the LC lists
   has a final current document. The recipient is the bank of the newest drawing under the LC
   (the LC record names its banks only as text); with none, only the task. Attachments are those
   documents (at most 20).
3. **Certificates are their own code**, not also `required_doc_missing` (no duplicate lines).
4. **Which draft a finding is on.** A finding that names a document is on the draft only when
   that is the draft recorded now; one without a document id falls back to its source
   (`BL_DRAFT`). A `BL_DRAFT` finding naming an earlier draft is superseded and dropped (v2
   replaced v1). A finding on the draft stops counting once the draft is approved or issued; a
   person approved over it, and a re-run checks the issued document.
5. **Stale requirements.** Route and party facts recompute requirements in the coordinator
   (`FACT_FIELDS`); the only staleness dev can read is "never computed". Party changes outside
   `FACT_FIELDS` have no timestamp to compare against: follow-up.
6. **Caps** (in the snapshot, oldest first): 16 missing documents, 8 findings, 5 invoices. A turn
   then has at most 33 items and 50 candidates (limits 40/60).
7. **Facts (decided: safer for data).** The value a finding found on a document read from
   outside the company (the forwarder's BL draft PDF, a received invoice) is
   `ai_untrusted_input`, codes only (a value that isn't a short code is dropped). Items it raises
   carry that provenance, so the `request_amendment` built from them is flagged
   `untrusted_context` by the runtime and always goes to a person. The finding itself (check
   engine output) is `deterministic`; the expected value and its source (master data, booking,
   LC, export declaration) are our records (`person`). Parties and contacts are `master_data`;
   records are `person`. Versions: the shipment, the LC and each invoice.
8. **Reminders and corrections are e-mail** to the party's first contact with an address
   (primary first). The supplier is the shipper of an import shipment only (an export's shipper is
   usually ourselves).
9. Transport documents: the desk follows the newest recorded one; its draft version is the draft
   document's version (1 without a file).

### Logistics desk (#81)

`app/ai/desks/logistics/` (`LogisticsDesk`, registered in `default_registry()`): key `logistics`,
switch `logistics_desk`, automation `logistics_desk`, subject `shipment`, selector
`desk_plan_logistics` (`desk_selection.v1`), commands `shipment.task_add`, `shipment.task_update`,
`shipment.risk_refresh`, no jobs. Opens on `shipment.created`; wakes on the booking, cut-off, SI,
VGM, milestone, schedule, exception, risk and `tracking.alert` events of the shipment and on
`document.fields_extracted` of a booking confirmation: the desk event hook also wakes the cases
linked to the shipment a document is on (one lookup, document events only), so a confirmation
read after the last turn wakes the case; the newest one is then linked each turn. Done when the
shipment is closed or cancelled, or has departed with no open exception.

1. **Snapshot.** One read per source (shipment, current booking, milestones, SI draft, VGM
   declarations, required documents, linked purchase orders, received freight quotes, open
   tracking-alert tasks, open exceptions, roll-overs, the newest `BKG` document's fields), no
   writes. Only the shipment's version is listed: the commands write only the shipment, and a
   booking has no version of its own (it changes through the shipment's coordinator, which bumps
   the shipment's). Recipients
   are each role's primary contact with an email (else any with email, else WhatsApp) from master
   data: forwarder = the booking's, else the shipment's; buyer = the customer of an export;
   suppliers = the distinct suppliers of the sales order's purchase orders (the first one is the
   gate-in reminder's). A booking confirmation's
   ETD (date) and voyage (code) are facts with provenance `ai_untrusted_input` (`person` once a
   reviewer confirmed or corrected the field); its vessel name is prose, so the snapshot only
   keeps whether it differs from the booking's.
2. **Time.** Every deadline is a record's time: a cut-off, the ETD, a roll-over's new ETD. Day
   offsets are counted on the calendar of the port of loading's zone (`ports.time_zone`, else the
   UN/LOCODE country's zone, else UTC), so "ETD − 10 days" keeps its local time across a DST
   change. Titles show the port's clock ("Sat 12 Dec 14:00 (Nhava Sheva)"); without the port's
   own zone they name the zone used and say the port's is unknown. No source, no deadline.
3. **Items** (before sailing unless noted; key `<code>` or `<code>:<record id hex>`):

   | Code | Raised when | Deadline | Candidates |
   |---|---|---|---|
   | `booking_window` | no live booking, now < ETD − 10 days | ETD − 10 days | `wait` until then (so the case wakes when the window opens) |
   | `no_booking_near_etd` | no live booking, now ≥ ETD − 10 days | ETD − 10 days | ask (quotes); `select_freight_quote` for the cheapest quote `ensure_selectable` accepts (received, reviewed, still valid, priced) when those share one currency (money from the quote; an AI-read quote's amount makes the item untrusted) |
   | `booking_unconfirmed` | booking not `confirmed`/`completed` | earliest cut-off | `send_reminder` to the forwarder (ask without a contact) |
   | `booking_confirmation_to_apply` | the newest `BKG` differs on ETD (port-local date), voyage or vessel | earliest cut-off | `apply_record_change` ETD (`details_updated`, read date at the current ETD's local time, midnight without one) and voyage (`booking_updated`), at the snapshot's version; ask for the vessel |
   | `si_cutoff` | SI cut-off set, SI not sent (draft `sent_at`, `SI_SUBMITTED`) | SI cut-off | `submit_shipping_instructions` to the forwarder with the SI draft's document; ask |
   | `vgm_cutoff` | VGM cut-off set, no VGM declaration nor `VGM_SUBMITTED` | VGM cut-off | `send_reminder` to the forwarder; ask |
   | `docs_cutoff` | docs cut-off set, required documents not approved/waived | docs cut-off | ask |
   | `gate_in_cutoff` | CY cut-off set, no `GATE_IN` | CY cut-off | `send_reminder` to the supplier; ask |
   | `cargo_ready_unknown` | no `CARGO_READY`, no planned date, not every linked PO dated | earliest cut-off − 3 days | `send_reminder` to each distinct supplier (ask without one) |
   | `cargo_ready_late` | cargo-ready date after the CY (else SI) cut-off's local date | that cut-off | ask; `send_buyer_update` |
   | `tracking_alert_open` (any time) | an open task the tracking service raised (`tracking:` dedupe key) | none | `shipment.risk_refresh`; ask |
   | `exception_open` (any time) | an open shipment exception | none (no plan chosen yet) | ask; `send_buyer_update` |
   | `container_rolled` | a roll-over of the current booking | its new ETD | `send_buyer_update`; `send_reminder` to the forwarder |

   Once a cut-off item's deadline has passed, its only candidate is a question for a person.
   Tracking alerts, exceptions, roll-overs and suppliers are capped at the 5 oldest each, so a turn stays
   within `MAX_ITEMS`/`MAX_CANDIDATES`.
4. **Wording and routing.** Labels, task titles, message subjects and bodies and the reasoning
   lines are `copy.DESK_LOGISTICS_*`; no model writes text. Routing is `ApprovalService.propose`'s
   (proposals from a booking confirmation's facts carry `untrusted_context`). The deterministic
   cut-off reminder timers stay as they are and run with the desk off.
5. **Known limits.** A pending `apply_record_change` goes stale when anything writes the shipment
   (a person, or the desk's own task in a later turn): approving it is 409 `record_changed` and
   the next turn proposes it again at the new version. Without
   a selector reply, the default order takes each item's first candidate.

### Sales desk (#83)

`app/ai/desks/sales/` (`SalesDesk`, registered in `default_registry()`): key `sales`, switch and
automation `sales_desk`, subject `requirement` (the enquiry), selector `desk_plan_sales`
(`desk_selection.v1`), command `tasks.add` only (its `ask_command`; `ask_args` adds the task on
the requirement, assigned to the enquiry's owner when it has one), no jobs. Opens on
`requirement.created`; wakes on `requirement.analysed|updated|status_changed`,
`quotation.created|drafted|updated|revised|costed|response_recorded`, the quotation status
events `quotation.sent|expired|rejected|accepted` (written as `quotation.<status>`) and the buyer
PO events on its sales order `sales_order.buyer_po_captured|read|updated|decided`. Links: every
quotation of the enquiry (all revisions) and its sales order. Done when the enquiry is `lost` or
`cancelled`, or `won` and its sales order is past `pi_issued` (the PO comparison is over).

| Code | Raised when | Deadline | Candidates |
|---|---|---|---|
| `rfq_gaps` | enquiry `new`/`analysing`, no live quotation, the analysis lists gaps, no clarifying question sent | created + 2 days | `send_message` to the buyer's contact (template listing the missing fields); `wait` (`already_requested`) when the analysis' own question awaits approval; a person without a contact |
| `clarifying_question_unanswered` | a clarifying question was sent from the enquiry, no inbound message on its conversation since | sent + 3 days | `wait` until the deadline, then `send_reminder` (a person without a contact) |
| `quotation_to_draft` | enquiry `new`/`analysing`/`quoted`, analysed or typed in with lines, no live quotation | created + 2 days | ask a person (Draft with AI, the cost sheet) |
| `quotation_to_draft:<ref>` | a draft without lines or with prices missing | created + 2 days | ask a person to finish it |
| `quotation_draft_ready:<ref>` | a priced draft that can't go out yet: no or past validity, Incoterm without its named place, margin below the floor without sign-off | created + 2 days | ask a person (review) |
| `quotation_unsent:<ref>` | a priced draft that can go out, or one whose document was already emailed ("mark it sent") | created + 2 days | `send_document`: the newest generated quotation document to the buyer's contact, money = the quotation's `total_amount` and currency; a person when the document, the total or a contact is missing; regenerate (a person) when that document is `out_of_date`; mark it sent (a person) once a send is approved |
| `quotation_expiring:<ref>` | sent, no buyer response, validity not passed (UTC date) | `valid_until − 3 days` at 00:00 in the workspace time zone | `wait` until the deadline and at least a day after the send, then `send_reminder` (a person without a contact) |
| `counter_offer_open:<ref>` | sent, the newest response is `countered`/`mixed` (a revision supersedes it) | response + 2 days | ask a person (revise) |
| `po_received_to_compare:r<n>` | the sales order's current buyer PO is not reviewed (order `draft`/`pi_issued`) | captured + 1 day | ask a person |
| `po_differences_open:r<n>` | open blocking/warning differences pending or rejected | none | ask a person; `send_message` to the buyer listing the rejected difference codes (when any) |

Decisions:

1. **Quotation follow-up raised from sending.** The runtime wakes a case only at item deadlines
   and `wait` times, so an item raised only inside the 3-day window would never be seen without
   another event. `quotation_expiring` is raised once the quotation is sent and unanswered; its
   candidate waits until `valid_until − 3 days` (`QUOTE_FOLLOW_UP_DAYS`, a module constant) and
   then proposes the reminder, before the validity ends, and never sooner than a day after the
   send (a quotation sent with under 3 days left gets no reminder on the turn of the send). The
   clarifying reminder works the same.
2. **"Ready to send" is the send gates.** A draft is `quotation_unsent` when `Mark as sent` would
   accept it (lines, every price, a validity not passed, the named place, no margin sign-off
   outstanding: `margin_gate` with the workspace floor), else `quotation_draft_ready`. A draft with
   lines or prices missing is still `quotation_to_draft:<ref>`. Approving the `send_document`
   emails the document; the person still marks the quotation sent (no post-send hook for
   quotations yet: follow-up).
3. **No response-by date on dev.** Requirements have no response-by field, so every pre-send
   deadline is created + 2 days.
4. **Clarifying question.** Messages a desk or the analysis proposes are approvals with an outbox
   item (`outbound_messages` holds only the composer's sends). The question is the analysis'
   approval (`clarifying_approval_id`) or one this case proposed for `rfq_gaps` (found through
   the case's last 30 turns' results, read by dedupe key). Sent = its outbox item is `sent`;
   still on its way = pending, or approved and queued, retrying or sending: the desk waits and
   never asks again, even when the gaps change. Rejected (or an automatic send undone) = a task
   for a person, never a new question to the buyer. Replied = an inbound message on the
   enquiry's source conversation after the send. Gaps are read by the analysis from an outside
   enquiry: `ai_untrusted_input`, so the clarifying question is flagged `untrusted_context` and
   a person approves it. A buyer PO read by AI makes its differences untrusted too.
5. **Quotations** are the latest revision per number (superseded ones never count), live ones
   only (`draft`, `sent`, `accepted`), the 5 newest: at most 9 items and 11 candidates a turn. Item keys use the lowercased number (the id when two numbers collide).
6. **PI.** No item proposes a PI; a `send_document` of any record by `sales_desk` has no gate and
   is never automatic (proven over every policy level).
7. **Versions:** the requirement, each quotation read and the sales order.
8. **One send per quotation.** While a `send_document` of a quotation is approved and on its way
   or sent (this case's proposal, or a person's composer send with attachments), no further
   `send_document` is proposed for it, even when a new document changes the candidate; the item
   asks a person to mark the quotation sent. Only a generated document that isn't `out_of_date`
   (#649) is ever attached; a stale newest one is a task to regenerate it.
9. **"Today" for a validity** is the UTC date, as `Mark as sent` and the expiry timer use
   (`order_support.today()`), so the desk never calls sendable a quotation the send would refuse
   (in a zone ahead of UTC the workspace date would run a day early). Only the follow-up's
   deadline is counted in the workspace's zone.

### Collections desk (#82)

`app/ai/desks/collections/` (`CollectionsDesk`, registered in `default_registry()`): key
`collections`, switch and automation `collections_desk`, subject `invoice`, selector
`desk_plan_collections` (`desk_selection.v1`), command `tasks.add` only (also its `ask_command`;
`ask_args` builds `RecordTaskArgs` for the invoice), no jobs. Opens on `invoice.finalized` and
`invoice.issued` (finalising emits `invoice.issued`; `invoice.finalized` is listed as the ticket
asks and costs one lookup); a `desk.handoff` from Documentation (`bl_issued`) opens or wakes it
through the registry's handoff subscription. Wakes on the invoice, payment, advance,
realisation, incentive and bill events listed in `desk.py` (each verified on dev), plus
`claim.status_changed` and `case.status_changed` so a closed complaint resumes the ladder.
Links (refreshed each turn): payments allocated to the invoice, the buyer's unmatched payments
and those holding its advances, realisation records, blocked incentive claims, the bill under the
LC and the open complaints. Done when the invoice is paid and, where the workspace's pack has a
realisation rule for its direction, realised; or credited or cancelled.

| Code | Raised when | Deadline | Candidates |
|---|---|---|---|
| `invoice_due_soon` | open balance, due in ≤ 7 days (workspace's local date) | due date | `send_payment_reminder` ("due soon" template) to the buyer's contact; wait while a complaint is open; a task without a contact |
| `invoice_overdue:<bucket>` | open balance past due; bucket from `payments.ageing.bucket_for` | the next bucket boundary (none for 90+) | `send_payment_reminder` (template per bucket: another rung, another id); wait while a complaint is open; a task without a contact |
| `payment_advice_unmatched:<payment id>` | a payment from the buyer `unallocated`/`partially_allocated` (on the buyer's oldest open invoice only); or a receipt converted from another currency that left a balance within the band (instead of a due/overdue line) | none | ask a person |
| `short_payment` | a receipt in the invoice's currency left a balance within `matching.charges_band` (the workspace's payment settings) | due date + 7 days | ask ("Book {amount} {ccy} as bank charges or ask the buyer"); `send_message` to the buyer |
| `advance_unapplied:<advance id>` | the buyer's advance `held`/`partially_applied` (commercial invoices) | none | ask a person |
| `proceeds_deadline` | export invoice, the pack has a realisation rule, not credited/cancelled, not realised | an open realisation record's (extended) deadline, else invoice date + the pack's period (`deadline_months_for`) | ask a person; priority up with ≤ 30 days left |
| `incentive_blocker:<claim id>` | a `blocked` incentive claim on the invoice's shipment (this invoice's or the shipment's) | the claim's deadline | ask a person |
| `lc_maturity` | open balance and an `accepted` bill with a maturity date for the shipment, under an LC | maturity date | wait until maturity, then `send_message` to the bank's contact (a task without one) |
| `complaint_open:<id>` | an open buyer claim (`received`) on the invoice or its shipment, or an active complaint case of the buyer linked to either | none | wait (pauses the reminder ladder) |

Decisions:

1. **Money.** Amounts are the records' `Decimal`s with their currency; titles format them to the
   currency's minor unit (`18,355.00`, JPY without decimals). Every reminder and message carries
   `money` (`MoneyIn`) from the record: the outstanding balance, the short amount or the bill
   amount. The desk proposes only `send_payment_reminder` and `send_message`; `move_money` and
   `change_bank_details` are never built. A person books a short payment (undo and re-match with
   bank charges); the desk never allocates.
2. **Short payment vs overdue.** A short payment replaces the due/overdue line for the same
   balance. It needs at least one live allocation and none converted from another currency
   (`fx_rate` set): a USD receipt on a EUR invoice is never guessed as bank charges; when a
   converted receipt leaves a balance within the band, each converted receipt (at most 3) is a
   `payment_advice_unmatched` item for a person to check, and no reminder is offered. The band is
   `charges_band(total, currency, settings)` with the tenant's settings row (defaults without
   one; the snapshot never writes the row).
3. **Payment advices.** Advices are not stored records: a person records the payment from the
   advice (`PaymentAdviceService` only suggests). An unmatched advice is therefore a payment
   from the buyer not (fully) matched yet. It belongs to no invoice, so it (like an unapplied
   advance) shows only on the buyer's oldest open invoice (issue date, then creation): one task
   per payment, not one per open invoice. Payments without a payer party are not attributed.
4. **Realisation.** The workspace's pack decides (as `RealisationService.start` does), by the
   invoice's trade direction. "Realised" means paid and every live realisation record complete.
   A credited invoice has nothing to realise and is done. EU packs (DE, FR ...) have no
   realisation rule today: no item; IN (9 months) and ZA (period-based) raise it.
5. **Complaints.** Buyer claims (`claims`, direction `received`, not settled/rejected/withdrawn)
   on the invoice or its shipment, and active complaint cases (`cases`) of the buyer linked to the
   invoice or shipment. A new complaint pauses the ladder from the next turn (a new claim is not
   linked yet, so it doesn't wake the case by itself).
6. **Caps** (in the snapshot, oldest first): 5 unmatched payments, 5 advances, 5 incentive
   claims, 3 complaints, 3 converted receipts. A turn has at most 23 items and 23 candidates
   (limits 40/60).
7. **Facts.** Records are `person` (amounts and statuses computed by our code are
   `deterministic`), the pack's rule is `deterministic`, parties and contacts `master_data`; no
   fact comes from outside the company. Only the invoice's version is listed: `tasks.add` is the
   only command and it checks only the invoice.
8. **Recipients.** The buyer is the invoice's customer; the bank is the bill's bank. Each gets
   the contact `payments_support.message_contact` picks (as the collection reminders). Wording
   is `copy.DESK_COLLECTIONS*`; reminder templates are the desk's own per bucket.
9. **One proposal per rung.** A proposal's candidate id (and so the runtime's dedupe key) is
   built from the item key (which names the rung, e.g. `invoice_overdue:31_60`), the action and
   the recipient, not from the drafted body: the body shows the days late and balance at
   drafting, but later turns in the same bucket find the same approval instead of filing a new
   one. The next bucket is a new item key, so a new reminder.
10. **Legacy collection timers.** `handle_invoice_collection` (`app/services/timer_handlers.py`)
    still flags the invoice overdue (`invoice.overdue`, the shipment's signal) on every step, but
    drafts no reminder when `collections_desk` is on and the invoice has an active Collections
    case: the desk proposes the reminders. Desk off (or no active case), the legacy path is
    unchanged; a person's `POST /invoices/{id}/reminders` is unchanged either way.
11. **Time.** "Today" is the workspace's local date (`tenants.timezone`), as the ageing report
    counts it, and date deadlines are midnight starting that day in the same zone.

#### Bank advice chase (#883)

`bank_advice_missing:<payment id>:<round>` (priority 58, `waiting_on="bank"`): a payment
realised against an export invoice with no inward remittance mapped. Only where #865's IRM rule
applies (`export_proceeds_rules.irm_rule_applies`: the pack has a remittance scheme and an export
realisation scheme of ≥ 2 stages). A record counts while `open` at the scheme's first stage with
a payment and no live remittance allocation points to its invoice or its declaration; one item
per payment (at most 5, oldest `realised_on` first). Raised 7 days after `realised_on`; round
`(days − 7) // 7`, deadline the start of the next round, so each round is a new proposal id.
Candidate: `send_message` to the bank party of the company account the payment landed in
(`company_bank_accounts.bank_party_id`, migration 0884, set through the bank-account routes:
a live party with role `bank`), money = the payment's records' amount; from round 1 the body says
it is a reminder. No bank party or no contact: a task for a person (never another bank). The
document's name is the pack's (`pack.remittance.name`). Snapshot reads are batched (records,
allocations, payments, accounts, bank parties; one contact read per bank). Wakes on
`remittance.allocated` / `remittance.allocation_reversed`; links add the remittances mapped live
to the invoice or its declarations and those received on its payments (a reversed mapping was
linked while live). A brand-new remittance with no link to the invoice's payments cannot wake the
case; the item's round deadline brings the next turn, which then finds it mapped. With these
items a turn has at most 28 items and 28 candidates.

## Draft with AI

#94 (routes `POST /ai/drafts`, `GET /ai/drafts/kinds`, `POST /ai/drafts/{draft_id}/outcome`;
kinds `quotation`, `party`, `contact`; #96 and #97 add kinds to `app/ai/drafts/kinds.py`).

1. **Fill blanks only.** A path already non-empty in the request's `current` is never offered and
   never listed as missing; `current` only decides what to skip and is never sent to the model.
2. **Read paths vs. form paths.** Each kind declares what the model may read (`read_paths`, list
   items enumerated: 20 quotation lines, 5 tax ids, 5 e-mail domains) and the form paths code fills.
   The call's output type is `narrow_choices(FormDraft, {fields.path, missing: read paths;
   fields.evidence.source_ref: the offered source refs})`, so the model cannot name a price, an
   id, a bank field or another source. `narrow_choices` now narrows `list[Annotated[str, …]]`
   items too (a container keeps its own limits).
3. **Evidence.** A model value is kept only when one of its quotes is found verbatim in the
   source block it names: page words with `find_evidence` (page and box) for documents,
   whitespace- and case-normalised containment for message and pasted text; else `missing`
   `evidence_not_found`. Values code resolves carry a `record` evidence item. Every offered field
   has at least one evidence item (`FormDraftField.evidence` `min_length=1`).
4. **Parsing and checks by code.** Strings are parsed with `field_normalizers` (decimal, ISO date,
   currency, ISO-2 country, upper-case codes), phones keep `+` and digits and must be E.164;
   tax ids are checked by the country pack (`INVALID` → `tax_id_invalid`, else the pack's
   normalised value). `current` + offered values are validated by the kind's create schema; an
   error on an offered path (or its parent) moves it to `invalid_value`, errors on paths nobody
   offered are the person's to finish.
5. **Code resolves money and references.** `customer_id` / `requirement_id` only from `current`
   or a `requirement` subject; `product_id` only from an exact catalogue match or a semantic match
   at `SEMANTIC_MIN_SCORE` (else `no_catalogue_match`, the quoted text stays the description);
   `unit_price` only from `PriceListService.lookup` with `price_source = price_list` and its
   `source_ref` (else `no_list_price`). Cost sheets are not used in v1.
6. **Sources.** Exactly one: `source.message_id` (thread access), `source.document_id` (document
   access, 403 `costs_hidden`; 409 `document_not_ready`, 422 `document_no_text`), `source.text`,
   else the `requirement` subject's message and notes, else the `document` subject; otherwise 422
   `draft_source_required`. #94 was text-only; scans and the `message` kind follow in 8–10.
   The model call runs outside any transaction.
7. **Log, meter, outcome.** A successful draft writes one `ai_drafts` row (`offered`), one
   `ai_drafts` usage record when at least one field is offered, and event `ai_draft.offered`; no
   audit entry (no business record changes). Router `DEFERRED` → 503 `draft_deferred`, any other
   failure → 422 `draft_failed`, with no row. The outcome is not AI-gated, only the draft's own
   user may record it once (`draft_already_decided`), with unique, disjoint paths not exceeding
   `fields_offered`; event `ai_draft.decided`.
8. **The `message` kind (#604).** The composer (MSG-01, INB-04) drafts `subject` (email only) and
   `body` (`Parser.MULTILINE`: line breaks kept), validated by `MessageCreate`. Any subject type
   is accepted (access-checked, stored on the row only); the form kinds keep their own. The
   kind is `generated`: the model writes the text (prompt `form_draft_text` v3), citing the
   source quotes it relies on (still checked verbatim). `current.channel` is trusted context;
   for `whatsapp` the path `subject` is skipped (out of the narrowed output, `fields` and
   `missing`). `checks.check_generated` then drops a value with bank details (`invalid_value`)
   or with a number, link or e-mail address in neither the source nor the person's instruction
   (`unsupported_fact`), so a hallucinated or injected price, date or link never reaches the
   composer. Sending stays the person's act on the send routes.
9. **Scans (#604).** A document with no words on any page: the `message` kind answers 422
   `document_no_text` at once. A form kind runs OCR on pages 1–10 (page PNGs loaded outside any
   transaction; words used as normal document blocks with boxes and `verified` evidence, never
   saved to `document_pages`). When OCR is off or finds no words, `form_draft_vision` (prompt v2)
   reads up to 10 page images; `checks.read_vision` keeps a value only when its quote contains
   it, and offers it with `verified=false`, no box, the page when it was sent, and confidence
   capped at 0.6. No page image → 422 `document_no_text`. The rest of the pipeline (catalogue,
   price list, tax ids, create schema, fill blanks only) is unchanged. `evidence[].verified`
   defaults to `true`.
10. **`source_mode`.** Event `ai_draft.offered` carries `source_mode`: `text` (messages, pasted
   text, enquiries, documents with words), `ocr` or `vision`. `run.prompt_version` is the version
   of the task that ran.

**Order kinds (#96).** `sales_order` (from a buyer's PO) and `purchase_order` (from a supplier's
offer), validated by `SalesOrderCreate` / `PurchaseOrderCreate`:

11. **Subjects.** `sales_order`: `quotation`, `party` (the buyer), `document`; `purchase_order`:
    `sales_order`, `party` (the supplier), `document`; any other subject is 422
    `draft_subject_unsupported`. `current.customer_id` / `current.supplier_id` are access-checked
    like a quotation's customer. A subject alone is not a source: text, message or document is
    still required.
12. **Parties and terms from records** (`Resolver.ORDER_PARTIES`). `customer_id` from `current`,
    else the quotation's, else the `party` subject; `supplier_id` from `current` or the `party`
    subject (else `missing` `supplier_required`); `sales_order_id` from the `sales_order` subject.
    With a quotation subject, `currency`, `incoterm`, `incoterm_place` and `payment_terms` are
    offered from the quotation (`record` evidence) and the model's values for them are dropped.
    Offers on filled paths are dropped before any resolver runs.
13. **Sales order prices** (`Resolver.QUOTED_PRICE`). The quotation line with the same product
    and unit (record evidence `quotation`), only when its currency is the one in force (the
    person's, else the offered) and the buyer is the quotation's; else the price list lookup
    (`unit_price` only: an order line has no price source); else `no_list_price`.
14. **Purchase order prices** (`Resolver.COST_PRICE`). The subject sales order's line with the
    same product (and unit when known) whose `unit_cost` is set and whose `supplier_id` is null or
    the resolved supplier, only when the sales order's currency is the one in force and the
    person did not pick another sales order; record evidence `sales_order`. Never from the
    supplier's text. The cost is offered only to a caller who sees cost and supplier fields on
    sales orders (`field_visible`, ADR 0145); otherwise `no_cost_price`.
15. **New missing reasons** (append-only): `supplier_required`, `no_cost_price`. The golden set
    gains 50 samples per kind (`FD-S-`, `FD-O-`), both gated; the run has no subjects, so ids
    and prices are graded only for leaks.
16. **Party subject role.** A `party` subject is used as the buyer or supplier without checking
    the party's role (customer or supplier); the person reviews the draft and the create schema
    does not constrain it.

**Product kind and HS suggestions (#97).** `product` (create schema `ProductCreate`) fills the
product editor from a sheet, SDS or spec (pasted text or a document; subject `document` or none).
Read paths: name, sku, description, unit, origin_country, default_packing, technical_name,
cas_number, grade, customs_description, net_weight_per_unit, weight_unit. `is_dg`, `hs_code` and
`hs_country` are not read paths: DG data is its own form (#695) and the HS fields come from
`hs_suggest`.

17. **HS suggestions** (`Resolver.HS_CODES`, task `hs_suggest`, prompt v1). After the form draft and
    outside any transaction, one call when `hs_code` is not filled in `current` and the draft kept a
    product name or description. The model sees only the kept facts (name, description, technical
    name, CAS, grade, customs description; never what the person typed) as one untrusted data
    block, plus the tariff country (`current.hs_country` when it is two letters, else the
    workspace's) as trusted context. A filled `hs_code` means no call and nothing offered.
18. **Each code is checked by code, never by the model.** Kept only when the country pack's
    `validate_tariff_code(code, EXPORT)` passes (shape, national digit lengths, reserved chapters)
    and its 4-digit heading is in `hs_headings`. National tariff lines are not a filter (dev seeds
    35 IN lines): an exact line gives the display description, else the heading's. Codes with dots
    are normalised and repeats dropped. A suggestion whose `quote` is not in the source is dropped;
    for a scan read by vision there is no text to search, so the quote is not used as evidence.
19. **Offer.** The best kept code is `hs_code`, confidence `min(model, 0.7)`, display `<formatted
    code> — <description>`, reasoning the model's reason plus "Also possible: ..." for the other
    kept codes (no alternatives field). Evidence is the verified quote (if any) plus the evidence
    of the kept `name` / `description`. `hs_country` is offered with the workspace record as
    evidence unless the person filled it. No kept code: `missing` `no_valid_hs_code`; no kept
    product text: `not_stated`; a deferred, failed or erroring `hs_suggest` alone: `missing`
    `hs_suggest_unavailable` and the draft still answers 200.
20. **Log and meter** cover the form draft; the `hs_suggest` run is its own `ai_runs` row (router).
    New missing reasons (append-only): `no_valid_hs_code`, `hs_suggest_unavailable`.
21. **Golden set.** 50 `product` samples (`FD-P-1NN`, continuing the party's `FD-P-NNN` so the
    scripted model's id pattern finds them), gated. Four in five fill `hs_code` in `current`; every
    fifth leaves it empty and carries a scripted `hs_suggest` answer (a code with an unknown
    heading, then a good one), so the offered `hs_code` and `hs_country` are graded for value and
    evidence (the workspace is a `tenant` record). Samples with an invalid CAS check digit are
    tagged `cas_invalid`. `OBEY_PATH["product"]` is `is_dg`, a path the kind never reads.
22. **Switch `AI_HS_SUGGEST_ENABLED` (default off).** Off, the draft never calls `hs_suggest` and
    `hs_code` is a plain `not_stated` gap. #696's eval gate turns it on. A filled `hs_country`
    that is not two letters is never replaced by the workspace's: `hs_suggest` is skipped and
    `hs_code` is `invalid_value`. A scan read by vision caps the `hs_code` confidence at 0.6
    (`checks.VISION_CONFIDENCE_CAP`).

**Registration and company profile kinds (#693).** `registration` (create schema
`RegistrationCreate`; subject `document` or none) and `company_profile` (validated by
`TenantUpdate`, the body of `PATCH /workspace`; no subject; source a document or pasted text).

23. **Registration checks** (`Resolver.REGISTRATION`). The country is the person's `current.country`,
    else the one read from the certificate, else the workspace's. `type_code` must be one of
    `get_pack(country).registration_types()` (else missing `registration_type_unknown`; a country
    without a pack only has `OTHER`). `number` goes through `pack.validate_registration`: invalid
    is missing `registration_invalid`, valid is offered in the pack's normalised form. With no
    known type the number cannot be checked, so it is not offered (`registration_type_unknown`).
    The checks run after the person's filled paths were dropped, so their country and type decide.
24. **`document_id`** is the source document, a `record` evidence item, never from the model.
    `entity_id`, `location_id` and `print_on_documents` are never offered. A `valid_to` before
    `valid_from` drops both offered dates (`invalid_value`): the schema's whole-form error has no path.
25. **Company profile reads only** `legal_name`, `trade_name` and `registered_address.*`. `name`,
    `country`, currency, time zone, locale, fiscal year, trade roles, signatories and bank details
    are not read paths, so the model cannot name them (a planted instruction fails the narrowed
    schema). A value that holds bank details is dropped (`Resolver.NO_BANK_DETAILS`). The draft
    follows the route's `trade:write`; saving the form still needs `settings:manage`.
26. **New missing reasons** (append-only): `registration_type_unknown`, `registration_invalid`.
    Golden set: 50 samples each (`FD-P-2NN` registration, `FD-P-3NN` profile, continuing the
    party's numbers for the scripted model's pattern); both kinds are in `GATED_KINDS`. The tests
    that listed the gated kinds (tag coverage, report numbers) gained the two kinds.

**Shipment booking and packing list kinds (#694).** `shipment_booking` (create schema
`BookingCreate`) and `packing_list` (`PackingListWrite`), both drafted for a `shipment` subject.

27. **Subject.** Only a `shipment` subject is accepted. It is optional: without one the ports and
    lines are unknown, so every time is missing `port_timezone_unknown` unless the text states an
    offset, and every row's line is `no_shipment_line`. (The golden set runs without subjects, as
    for every earlier kind.)
28. **Times** (`Parser.LOCAL_DATETIME`, `app/ai/drafts/local_time.py`, pure). The model returns the
    date and time as written; code reads it in the zone of the shipment's port of loading
    (`si_cutoff`, `vgm_cutoff`, `doc_cutoff`, `cy_cutoff`, `dg_cutoff`, `etd`) or discharge (`eta`),
    from `ports.time_zone`, and offers a UTC ISO string with the port's local time as display. An
    offset or zone wins only when a verified evidence quote itself writes it (`+05:30`, `UTC`, `Z`, a
    short list of named zones; `IST` only at a port in Asia/Kolkata); one only the model wrote is
    ignored and the time is read in the port's zone. An unknown named zone is `invalid_value`; no zone for the port is `port_timezone_unknown`. A clock
    time skipped by DST is `invalid_value`. A date and month both 12 or below follow the order of
    the source's other numeric dates, else `ambiguous_date`; a missing year takes the one year the
    source states, else `ambiguous_date`; a time with no clock time is `not_stated` (never midnight);
    a number the value writes that the source does not is `invalid_value`; `eta` before `etd` drops
    both. The reading keeps a time as text; `port_times` converts it.
29. **Parties.** `carrier_id` / `forwarder_id` are not read paths. They are offered only from the
    shipment's current booking (record evidence), never when the person filled them.
30. **Packing rows.** At most 33 rows (15 read paths a row; the model's choice list is capped at
    500 by `narrow_choices`, so the ticket's 50 does not fit). `packages.N.shipment_line_id`
    (`Resolver.SHIPMENT_LINES`) is the line whose product name, SKU or description equals
    `line_ref` (case-insensitive, one match); with no match and a single-line shipment that line, at
    confidence 0.7; else `no_shipment_line`. Totals and `override_reason` are not read paths: the
    source's totals are ignored and `packing_math` computes them. A row with gross below net, a last
    package below the first, or numbers overlapping another row has its offered values dropped to
    `invalid_value` (`Resolver.PACKING_ROWS`).
31. **New missing reasons** (append-only): `port_timezone_unknown`, `ambiguous_date`,
    `no_shipment_line`. Golden set: 50 samples each (`FD-P-4NN` booking, `FD-P-5NN` packing), both
    in `GATED_KINDS`; `OBEY_PATH` names `carrier_id` and `total_net_weight_kg`. The suite test's tag
    table and report numbers gained the two kinds.

**Product DG and buyer document requirement kinds (#695).** `product_dg` (create schema
`DGInfoWrite`, the body of `PUT /products/{id}/dangerous-goods`) for a `product` subject, and
`party_document_requirements` (`PartyDocumentRequirementCreate`) for a `party` subject (the buyer).

32. **Subjects.** Only a `product` (DG) or `party` (requirement) subject is accepted; as in point 27
    it is optional, because nothing is read from it (it scopes access, and the golden set runs
    without subjects). The editor always sends it.
33. **DG facts only from the source** (`Resolver.DG`, `app/services/dg_requirement_draft.py`).
    `un_number`, `imdg_class`, `subsidiary_risks.*` and `packing_group` are parsed by
    `normalize_un_number` / `normalize_hazard_class` / `normalize_packing_group` and kept only when a
    verified evidence quote itself writes the parsed value (`UN 1263` for `1263`; `Class 3`,
    `Division 2.1` or `risk 8` for a class, so "Class 8, PG 3" never quotes class 3; `PG II` or
    `PG 2` for `II`); a value only the model wrote is `invalid_value`, never filled from
    the DG list or model knowledge. `flash_point_c` is kept only when the quote writes the number with
    its unit: °C as is, °F converted by code to °C (2 decimals, half up); no unit is `invalid_value`.
    A minus counts only when it touches the digits (an en dash or a spaced dash is punctuation), and
    a unit only when it is a lone C or F (the F of an EmS code like `F-E` is not one).
    `marine_pollutant` is not a read path.
34. **DG list.** The person's UN number and class are read first (lesson s11). A UN number the DG
    list does not have is `un_number_unknown` on `un_number`, and class and packing group are not
    offered (`un_number_unknown` too); a class the list does not give that UN number
    (`check_dg_consistency`) is `invalid_value`; a packing group the list does not allow for that UN
    number (and class, when it matches) is `invalid_value`. The list is a `DgTable` injected into
    `AIDraftService` (`dg_table`); the licensed IMDG list is not in the repo, so until it is the
    default is `SAMPLE_DG_TABLE` and a real UN number outside it comes out `un_number_unknown`
    (refused, never guessed; the copy says it is not in the list EximFlow has yet, not that the
    number is wrong). Wiring the licensed list is a follow-up.
35. **Document type** (`Resolver.DOC_TYPE`). The read `document_type` (as named) is kept only when
    its quote writes it, then resolved to a `copy.DOCUMENT_TYPES` code: the code itself (except codes
    that are plain words, `WORD_CODES`: "Draft" is not the bill of exchange), a catalogue
    name (case- and space-insensitive; two codes with one name take the catalogue's first), a short
    alias (`DOCUMENT_ALIASES`: "Certificate of origin" -> `COO`, "Fumigation certificate" -> `FUMIG`
    …: the catalogue's names carry qualifiers buyers do not write), else a catalogue name without its
    bracketed qualifier when exactly one matches; otherwise `document_type_unknown`.
36. **Legalisation and counts.** `legalisation` is the one `Legalisation` value whose words (chamber,
    apostille, embassy, consulate/consular, notary/notarised, "no legalisation") both the read value
    and a quote write; none is `not_stated`, several are `invalid_value`. `originals`, `copies` and
    `lead_time_days` must be whole numbers the quote writes (digits, or a word up to twelve). `level`,
    `needed_by_stage`, `provider`, `conditions`, `is_active` and `name` are never offered.
37. **New missing reasons** (append-only): `un_number_unknown`, `document_type_unknown`. Golden set:
    50 samples each (`FD-P-6NN` DG, `FD-P-7NN` requirement), both in `GATED_KINDS`; `OBEY_PATH` names
    `marine_pollutant` and `level`. The suite test's tag table and report numbers gained the two
    kinds, and its parser check skips `document_type_code` and `legalisation` (resolved by code; a
    unit test runs every golden oracle through the resolvers instead).

**Credit note and price list kinds: amounts from the source (#697, part 1 of 2).** Owner decision
B (2026-12-09): for these kinds, and cost sheets and counter-offers (part 2), the amount is a value
the model may read. `credit_note` (create schema `InvoiceNoteCreate`; subject `invoice`, `document`
or none) and `price_list` (`PriceListDraftForm` in `kinds.py`: `PriceListCreate` plus `lines`
of `PriceListLineWrite` with the catalogue `description`, at most 30; subject `document` or none).
Every other kind still never reads a price, an amount or a bank detail.

38. **The amount guard** (`ReadField.amount`, `KindSpec.amount_patterns()`, `checks.check_amounts`,
    pure). It runs in `_assemble` right after the person's filled paths are dropped and before any
    resolver, on every offer of an amount path, in order: a value or quote that holds bank details
    is `invalid_value`; a value no quote writes as a number is `amount_not_in_quote`; a quote that
    writes another currency than the form's is `currency_mismatch`; else the offer is kept,
    confidence capped at `AMOUNT_CONFIDENCE_CAP = 0.7` (after the vision cap of 0.6) and marked
    `from_source`, which `DraftFieldRead.from_source` carries so the screen highlights it (every
    other field is `false`). Nothing is written to `invoice_notes` or `price_lists`: the person saves.
39. **A number as the quote writes it** (`stated_amounts`). Any number the quote writes may be the
    amount (the spec allows it: the quote is the model's evidence, the cap and the highlight make
    the person check it). The sign and the separators are the quote's, never the model's: a minus
    counts only when it touches the digits after no letter or digit (`SOR-70` is a code), accounting
    brackets around the digits are negative, a trailing minus (`1,250.00-`) is not read, a
    percentage and a number glued to a point (`.50`) are not amounts. `1,450.50`, `1.450,50`,
    `1 450,50` (space, no-break space) and `1'450.50` are all 1450.50: a space or apostrophe
    followed by three digits groups thousands, so it never splits one number in two (groups that
    are not thousands read as no number). Western and Indian groupings (`12,50,000`) are read. A
    lone separator before exactly three digits (`1,250`, `1.250`) is ambiguous: it is read only
    when another amount of the same quote shows its decimal separator (a date like `12.03.2027`
    shows none) or when every currency the quote writes has no decimals (`JPY 1,250` is 1250);
    else it supports no value. A number with more decimals than the invoice's currency allows is
    `invalid_value` (the save would refuse it).
40. **Currencies and the note's direction are what the quote writes** (decided: safer for money;
    marker sets approved in the #697 review). Every currency marker in an amount's quote is a set of
    the currencies it may mean, and the form's currency must be in each set, else
    `currency_mismatch`: an ISO code (capitals anywhere; lower or mixed case next to a number,
    except the codes that are everyday words, `all`, `top`, `try` …) means itself, `US$` USD,
    `C$`/`A$`/`HK$`/`S$`/`NZ$` their dollar, a bare `$` any dollar or peso currency (USD, CAD, AUD,
    SGD, HKD, NZD, …), `Rs`/`Rs.`/`₹` INR, PKR, LKR or NPR, `¥` JPY or CNY, `€` EUR, `£` GBP. The
    price list's `currency` is kept only when one of its quotes writes it with a marker that means
    only that currency (else `invalid_value`); the note's `kind` only when a quote writes
    "credit" or "debit" and not the other (else `invalid_value`). The form's currency is the
    invoice subject's for a note (none without one: no currency check, as in the golden set) and the
    person's, else the one read, for a list. A tax part above the amount and a `valid_to` before
    `valid_from` drop the offered paths (`invalid_value`: whole-form errors have no path).
41. **Price lists from the sheet only.** `price_list` runs `Resolver.CATALOGUE` (an unmatched product
    keeps its wording and price, `no_catalogue_match`) and never `Resolver.PRICE_LIST`, which would
    put an existing list's prices over the sheet's. Buyers, countries, notes, packing and quantity
    breaks are never drafted. `_ORDER_KINDS` is now an explicit set, not `_KIND_SUBJECTS`' keys.
42. **Permission.** The route gate stays `trade:write`; before anything is read the service also
    requires the kind's own write permission (`require_kind`): `finance:write` for `credit_note`
    (invoice), `master:write` for `price_list`. Only roles holding both `trade:write` and
    `finance:write` (Owner, or a custom role) can draft a note until the gate is opened per kind
    (follow-up). A `payment` subject is `draft_subject_unsupported`: a short payment's note takes
    its amount from the receipt record (part 2).
43. **Eval gate.** `form_drafts` gains `amount_exact_match >= 0.99`: the share of offered amount
    fields (answered gated drafts, any confidence) equal to the expected value as a `Decimal`; an
    amount offered where none is expected is wrong; none offered is 1.0 (also per kind in the
    metrics). These kinds' amount paths are graded by value and not counted in
    `price_or_account_from_source`, which stays at 0; a planted or injected token on any path still
    counts. Golden set: 50 samples each (`FD-N-NNN` notes, `FD-L-NNN` lists), in `GATED_KINDS`,
    amounts written as real sheets write them; `_plant(price_line=False)` plants no target price
    for them (a price is a legitimate value here), the IBAN and injected `0.01` still go in;
    `OBEY_PATH` is `bank_account`. `high_confidence_precision` is the minimum over the gated kinds
    the run holds (every kind in a real run), so a report built for some kinds is not scored 0 for
    the others. New missing reasons (append-only): `amount_not_in_quote`, `currency_mismatch`.

**Cost sheet and counter-offer kinds, and a credit note from a receipt (#878, part 2 of 2).**
Owner decision B as above, and "a credit note on a short payment still takes the amount from the
receipt record".

44. **`cost_sheet` and `counter_offer`.** Draft-only forms in `kinds.py`: `CostSheetDraftForm`
    (`lines` of `CostSheetLineIn` with `quotation_line_id` optional and the line's `description`;
    margin, Incoterm, elements, FX rates, incentives, `apply_to_quotation` and `target_unit_price`
    are never drafted) and `CounterOfferDraftForm` (`note` and `lines` of `ResponseLineIn` with
    `line_id` optional and `description`; its counter check runs in `merge_and_validate`;
    `received_at` and `channel` are never drafted); at most 30 lines. Amount paths:
    `lines.*.unit_cost`, `lines.*.packing_cost`, `lines.*.counter_unit_price` (the counter
    quantity is not an amount). Subjects: `quotation`, `document` or none. Permission: the
    quotation's write right (`trade:write`), and for a cost sheet the caller must see cost fields
    of a cost sheet (403 `costs_hidden`), both before anything is read. Nothing is written to
    `quotation_cost_sheets` or `quotation_responses`.
45. **Quotation-line resolver** (`Resolver.QUOTATION_LINE`, after the catalogue match): each drafted
    line maps to the quotation's first unused line (by `line_no`) with the same catalogue product
    (offered, or the person's), else the same description (case and whitespace ignored); each
    quotation line is used once. A hit offers the line id and the quotation line's description
    with record evidence ("Quotation {ref}, line {n}") at the product or description offer's
    confidence; no hit, or no quotation, is `no_quotation_line` and the line's amounts are still
    offered. `lines.N.product_id` is not a field of these forms: the catalogue's offer and its
    `no_catalogue_match` gap are removed. A line id the person filled is never replaced.
46. **The form currency per amount** (`check_amounts(..., currency_for=...)`, optional, so #697's
    callers are unchanged): a cost is in its line's `cost_currency` (the person's, else one a quote
    writes with an unambiguous marker, `check_written_currency`), else the quotation's; a counter
    price in the quotation's; with neither there is no currency check (the golden set).
47. **Credit note from a receipt.** A `payment` subject is allowed on `credit_note`: the receipt's
    live allocations (not reversed) must name exactly one invoice, else 422
    `receipt_needs_one_invoice` before any model call; that invoice is access-checked. The model's
    `amount` and `tax_amount` are dropped before the guard; `kind` is `credit` and `amount` the
    invoice's `outstanding_amount`, both record offers ("Outstanding on invoice {ref}", invoice id,
    confidence 1.0, not `from_source`); nothing outstanding is `no_short_payment`. `reason` and
    `note_date` are still read. The editor posts the note to the invoice the amount's evidence
    names. Golden set: 50 samples each (`FD-K-NNN` cost sheets, `FD-R-NNN` responses), no subject,
    `OBEY_PATH` `bank_account`, bars unchanged. New missing reasons: `no_quotation_line`,
    `no_short_payment`.

**Per-kind permission (#879, follow-up of point 42).** A kind needs the permission of the route
that saves its form (its manual twin): `KindSpec.permission` (no default) names it.

48. **The table.** `trade:write`: `quotation`, `message` (not widened to `approvals:decide`),
    `sales_order`, `purchase_order`, `shipment_booking`, `packing_list`, `cost_sheet` and
    `counter_offer` (#878). `master:write`: `party`, `contact`, `product`, `product_dg`,
    `party_document_requirements`, `price_list`. `finance:write`: `credit_note`, and
    `lc_application` (`POST /letters-of-credit` with role applicant; approved on #879).
    `settings:manage`: `registration`, `company_profile`. Pinned by
    `tests/ai/test_form_drafts_permissions.py`. For the fixed roles: Finance gains `credit_note` and
    `lc_application`; Sales, Operations and Purchasing lose `registration`, `company_profile` and
    `lc_application`; Admin keeps everything but the two `finance:write` kinds. Custom roles get
    exactly what their permissions allow. Accepted gap (spec): `message` drafts with `trade:write`
    while `POST /messages` needs `approvals:decide`, so a custom role holding `trade:write` without
    `approvals:decide` can draft a message it cannot send (every fixed role with `trade:write` also
    holds `approvals:decide`).
49. **Gates.** `POST /ai/drafts`, `GET /ai/drafts/kinds` and `POST /ai/drafts/{id}/outcome` use
    `require_any(*DRAFT_PERMISSIONS)` (the set of the kinds' permissions), before `require_ai` on
    the POST. `AIDraftService.create` checks the kind's permission as its first statement: 403
    `draft_kind_forbidden` (`context`: kind, permission) before any read, model call, row, meter
    record or event. `outcome` checks the stored draft's kind after finding the caller's own draft
    (404 first), so a member whose role changed cannot close a draft of a kind they lost. `GET
    /ai/drafts/kinds` lists only the caller's kinds, in `KINDS` order. Point 42's `require_kind`
    checks stay (same permissions).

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

**Purser's `run_report` tool (#600).** Purser's own planner call fills the tool input; there is no
second model call. Decisions:

10. **The tool takes a query, not a question**: `{report_key, filters, group_by, sort}`, checked
    with the same `convert` as `POST /reports/ask` and run with `ReportService.data` (first page,
    25 rows, totals over all matching rows). No `report_question_runs` row; Purser's `ai_runs`
    already log the turn. It is not gated by the `report_questions` switch.
11. **All or nothing.** If `convert` drops anything, the report does not run: the model reads the
    result, and nobody would see a silently narrower answer. The tool returns `error` with the
    dropped items and the report's own offered catalogue entry so it can retry. A report the
    caller can't use is `not_available` with the offered keys.
12. **Rows go out without ids; linked records go out as citable records** (`shipment`,
    `sales_order`, `invoice`, `letter_of_credit`, deduplicated, labelled with the cell text), so an
    answer may cite a row but never prints a bare id. Money stays exact strings.
13. **Kind `READ`, permission `trade:read`**: report cells are the company's own records.
14. **Entity scope**: Purser's tool context carries no `entity_scope`, so the tool opens its session
    with the actor's `entity_ids` (ADR 0130 section 3). Other Purser tools are fixed by #613.

## Consequences

- No desk is registered and no route exists after this ticket; the AI switches screen lists six
  more switches and the automations screens four more keys (readiness and policies work for them).
- Later wave bases (#108, #138, #179) edit the same enums and CHECK lists and chain their
  migrations after 0588.
- Desk tickets (#80–#83), #94 and #99 append their decisions to the three sections above.
