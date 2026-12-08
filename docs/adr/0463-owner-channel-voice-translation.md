# 0463 · AG3: owner channel, approval tokens, voice notes and translation switches and tables

- Status: accepted
- Date: 2026-12-08
- Extends: ADR 0080 (AI feature switches), ADR 0210 §7–§8 (WhatsApp as an owner interface, voice,
  other companies' systems), ADR 0212 (shadow mode), ADR 0006 (no Postgres enums, forced RLS)
- Screens: AI-06 / SET-01 (AI switches) · Ticket: #108 (epic E05)
- Replaces the ids older plans and tickets named (ADRs 0217 and 0267): every AG3 ticket (#124,
  #125, #127, #130, #131) appends to this ADR.

## Context

Wave AG3 builds the owner WhatsApp channel (#124), phone approvals (#125), the voice notes API
(#127), Purser on WhatsApp (#130) and multilingual drafts (#131). They run in parallel on disjoint
files, so the shared contract lands first in one migration (0597) and this ADR: two AI switches
with deployment flags and manual-twin copy, two approval risk flags, the tables and columns the
five tickets write, and their models. Nothing user-visible runs after this change except two more
rows on the AI switches screen: no service, route, worker or vendor adapter is added.

## Decision

1. **Two AI switches** (`AIFeature`):
   - `voice_notes` ("Voice notes"): voice notes and calls into records, transcripts and proposed
     tasks, notes and replies (ADR 0210 §7). Deployment flag `AI_VOICE_NOTES_ENABLED`. Manual
     twin: "Type the note yourself." The existing `voice_minutes` meter already names this key.
   - `translation` ("Translation"): drafts in the recipient's language with an English
     back-translation. Deployment flag `AI_TRANSLATION_ENABLED`. Manual twin: "Use a message
     template written in their language, or write the message yourself."
   - Neither is in `SHADOW_FEATURES` yet: no voice or translation `ShadowJob` exists, and the
     shadow test pins `SHADOW_FEATURES` to the features of existing shadow jobs (same decision as
     ADR 0456 for the desks). `PUT /ai/features/{key} {"mode": "shadow"}` answers 409
     `ai_shadow_unsupported`; #127 and #131 add each key together with its `ShadowJob`.
   - Both leave `evals/gates.yaml` `planned_features`; their eval jobs stay as they are.
2. **Two approval risk flags** (`RiskFlag`): `voice_origin` (drafted from a voice note, ADR 0210
   §7) and `translated` (the words were machine-translated), each with a label in
   `SCAN_FINDING_LABELS`. `approvals.risk_flags` has no CHECK, so no migration change. A risk flag
   puts an approval in tier B (step-up) on the phone (ADR 0210 §7).
3. **Value sets** in `app/core/owner_channel_constants.py` (pure): `UserChannelKind`,
   `ApprovalTokenAction` (`approve`, `reject`, `step_up`), `VoiceNoteOrigin`, `VoiceNoteStatus`,
   `VoiceProposalKind`, `VoiceProposalStatus`; `APPROVAL_TOKEN_TTL` = 15 min,
   `PHONE_RELINK_SUSPENSION` = 24 h, `E164_PATTERN`. Each is mirrored by a CHECK in 0597.
4. **Tables** (migration 0597):
   - `user_channels` — **global** (no `tenant_id`, no RLS; the app role has SELECT, INSERT,
     UPDATE and **no DELETE**), like `users` and `webhook_events`. The owner WhatsApp webhook must
     find the user from the sender's number before it knows the workspace. One row per link: E.164
     `address`, HMAC-SHA256 hash of the one-time code with its expiry and attempt count,
     `verified_at`, `opted_in_at`, `locale`, `active_tenant_id`, `suspended_until`, `revoked_at`.
     It is reached only through code that filters by `user_id` or `(channel, address)`.
   - `member_channel_prefs` (tenant, forced RLS): per membership and channel, the message kinds
     the member wants, quiet hours and time zone.
   - `approval_action_tokens` (tenant, forced RLS): one-time button tokens, stored as SHA-256 hex
     only, bound to an approval version and a membership, with expiry and `used_at`.
   - `voice_notes` (tenant, forced RLS, archived not deleted): one row per note with origin,
     recorder, party, message, language, duration, size, storage key, status, transcript, subject
     and billed minutes.
   - `voice_note_proposals` (tenant, forced RLS): what a note suggests (task, note, memory, reply,
     question) with evidence `{start_ms, end_ms, quote}`, confidence, and the person's decision.
   - `translation_glossary` (tenant, forced RLS, archived not deleted): a workspace's terms per
     target language (BCP 47), one live entry per normalised term and language.
   - `memberships.phone_approval_limit_amount` / `_currency` (`numeric(18,4)` + `varchar(3)`).
   - `ai_feature_settings.feature` CHECK widened from its live values; the downgrade deletes rows
     with the two keys first and removes only those two values.
5. **`voice_transcripts` is folded into `voice_notes.transcript`**: one transcript per note, so a
   transcript id is the voice note id (the `voice_minutes` emitter's `transcript_id` is the note
   id). ADR 0210 §7 named a separate table; this replaces it.
6. **Decided in spec** (engineering):
   1. `voice_notes` and `translation` are not in `SHADOW_FEATURES` (item 1).
   2. `user_channels` is global (no `tenant_id`, no RLS, no DELETE grant). Unlinking sets
      `revoked_at`; rows are never deleted by the app.
   3. One live verified link per number across the platform (partial unique index
      `uq_user_channels_live_address` on `(channel, address) WHERE verified_at IS NOT NULL AND
      revoked_at IS NULL`) and one live link per user per channel (`uq_user_channels_live_user`
      on `(user_id, channel) WHERE revoked_at IS NULL`). A revoked link frees the number.
   4. A number change or provider re-registration suspends phone approvals for 24 h: a
      `suspended_until` timestamp, not a boolean.
   5. `memberships.phone_approval_limit_*` NULL means **no amount may be approved by button**:
      anything with an amount steps up (#125 enforces it).
   6. `member_channel_prefs.kinds` defaults to `[]`: nothing is sent on WhatsApp until the member
      opts in to kinds (Meta opt-in rules).
   7. Foreign keys: credentials and preferences follow their parent (`CASCADE` from `users`,
      `memberships`, `approvals`); business records use `RESTRICT` (`voice_notes.party_id`,
      `voice_note_proposals.voice_note_id`) or `SET NULL` (people). `voice_notes.message_id` has
      no foreign key because `messages` is range-partitioned.
   8. `subject_type` columns have no CHECK (validated in code, like `ai_drafts`, ADR 0456), so new
      subject kinds don't widen these tables.

## Owner channel

(Filled in by #124.)

## Phone approvals

(Filled in by #125.)

## Voice notes

(Filled in by #127.)

## Purser on WhatsApp

(Filled in by #130.)

## Translation

(Filled in by #131.)

## Consequences

- After this ticket the AI switches screen lists two more switches; nothing else changes for users.
- #124, #125, #127, #130 and #131 build on these names; changing a table, column or enum value
  needs the orchestrator. Each appends its decisions to the section above that names it.
- #124 adds `user_channels` (a phone number is personal data) to data-rights export and erasure
  and to the retention map. Party merge already covers `voice_notes.party_id` (RESTRICT): it
  finds every foreign key into `parties` from the schema (`app/repositories/party_merge.py`,
  `party_references`).
- Workspace exports omit `approval_action_tokens.token_hash` (`EXPORT_OMITS` in
  `app/repositories/data_rights.py`), as they omit `api_keys.secret_hash`.
- #125 resolves the tenant from `user_channels.active_tenant_id` (or the button payload) before
  reading `approval_action_tokens`, which are under RLS.

## Owner decisions still open

- WhatsApp provider for the platform number and counsel's read of Meta terms §4.7 (ADR 0210 §14
  item 2, `docs/product/DECISIONS.md` D-AI-2).
- Speech-to-text provider (ADR 0210 §14 item 3, #118, `status:needs-owner`).
- Zero-data-retention terms with each speech and model provider before real customer data flows
  (ADR 0210 §14 item 10).
