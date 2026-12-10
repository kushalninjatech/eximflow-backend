# 0393 · Report schedules: definitions, and a standing approval for outside recipients

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0058 (internal approval actions and appliers), 0074 (archive, not delete), 0109-0111 (reports, exports), 0392 (dashboards)
- Screens: RPT-15 · Build Map: BM-174 · Issue: #264 (owner decision on the issue, 2026-12-10: option A, standing approval)

## Context

A member wants a report (optionally a saved view of it) or a dashboard emailed daily, weekly or
monthly at a local time: to colleagues, and sometimes to outside addresses (a bank's relationship
manager, a buyer's logistics desk). Hard rule 2 says nothing leaves the company without an
approval. Asking a person before every run would defeat a schedule; never asking would break the
rule. This ADR covers the definitions; sending is the "report schedule runs" ticket.

`send_document` can't carry this approval: it is a message (`sends_message`, not applied
internally, so no applier runs), and `propose` needs a party contact, while an outside recipient
here is a plain email address.

## Decision

1. **Tables.** `report_schedules` (RLS, versioned, archivable): name, target (`{kind: "report",
   report_key, saved_view_id}` or `{kind: "dashboard", dashboard_id}`), cadence, format (`xlsx`,
   `csv`, `pdf`; a dashboard `xlsx` or `pdf` only, 422 `format_not_supported`), recipients,
   subject, message, `skip_if_empty`, status (`pending_approval`, `active`, `paused`, `rejected`),
   `approval_id`, `rejection_reason`, `created_by`, `next_run_at`, `last_run_at`,
   `last_run_status`, `approved_fingerprint`. `report_schedule_runs` (RLS) is the runner's log.
2. **Cadence.** `daily`; `weekly` on ISO weekdays; `monthly` on day 1-28 or the last day (-1), at
   "HH:MM" in an IANA zone (default: the creator's profile zone, else the workspace's).
   `next_run_at` (UTC) comes from a pure function that keeps the local wall time across
   daylight-saving changes (a skipped time runs just past the change, a repeated one at its first
   occurrence). Only a live `active` schedule has a `next_run_at`.
3. **Recipients** are members by `user_id` (address and name from the member record, never from
   the request; 422 `recipient_not_member` unless an active member) or email addresses. An
   address that is an active member's counts as that member; any other is `external`. At most 20.
4. **Outside recipients need a person: `approve_report_schedule`.** A new internal decision
   (`is_decision`, `applies_internally`, `NEVER_AUTOMATIC`; only Purser's "any action" set holds
   it, and a schedule proposes it under `purser` with person provenance). Migration 0494 adds it
   to the approvals and autonomy-policy action-type CHECKs and to their never-automatic lists from
   the live definitions, so the database refuses a policy above `always_ask` for it and an
   approval decided by a policy. Its applier (`ReportScheduleApprovalApplier`, wired in
   `deps.py`) runs in the approval's transaction: approved, the schedule becomes `active` and
   records `approved_fingerprint`; rejected, it becomes `rejected` (the reason is the one the
   person gave on the approval). The approval service is unchanged.
5. **Standing approval.** The fingerprint is sha256 of the target, format, sorted outside
   addresses, subject and message. Approved once, every later run whose current fingerprint
   equals `approved_fingerprint` sends with no new approval; the runs ticket checks it before
   each send. A change to any of those five sends the schedule back to `pending_approval` with a
   new approval (a pending one is cancelled first); a change to the name, cadence,
   `skip_if_empty` or the member recipients doesn't (while an approval is still pending, a new
   cadence re-asks too, so the approval names the cadence approved). For a saved-view target the
   fingerprint covers the `saved_view_id`, not the view's filters or columns: a later edit to the
   saved view does not ask again. Removing every outside recipient makes it
   `active` with no approval. The applier refuses (409 `schedule_changed`, the approval stays
   pending) an approval the schedule no longer waits for or whose fingerprint differs.
6. **Access.** Any member with `trade:read` reads the workspace's schedules; creating one needs
   the target to be readable (403 `target_not_readable` for a report the caller's permissions
   don't open or another member's personal dashboard; 404 `dashboard_not_found`; 422
   `unknown_report`). Only the creator or a `settings:manage` member changes, pauses, archives
   or restores it (403 `schedule_change_not_allowed`). The report is rendered at send time with
   the creator's current access (runs ticket).
7. **Status moves.** pause (`active` → `paused`), resume (`paused` → `active`, 409
   `schedule_rejected` on a rejected one), DELETE archives, restore keeps the status it had. All
   need a current `If-Match`; status is checked before the version. Every write is audited and
   emits `report_schedule.created|updated|paused|resumed|archived|restored|approved|rejected`.

## Consequences

- One approval per schedule and outside-recipient list instead of one per run; the audit trail
  shows who approved what, and any change to what leaves the company is asked again.
- Editing a paused schedule's outside recipients makes it `pending_approval`; once approved it is
  `active` (the person resumes nothing).
- The runs ticket must refuse to send to outside recipients unless the schedule is `active` and
  its fingerprint equals `approved_fingerprint`.
