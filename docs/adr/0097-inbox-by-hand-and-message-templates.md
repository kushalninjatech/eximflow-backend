# 0097 · The inbox by hand and message templates

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0035 (inbox), 0049 (Smart inbox), 0052 (sandboxed templates), 0080 (manual twins)
- Implements: API_PLAN §13 `PATCH /inbox/threads/{id}`, replies, save attachment, message
  templates; checklist §4.14; INB-01, INB-02, INB-04, MSG-02

## Decision

1. **Thread state is the team's** (`message_threads.assigned_to/assigned_at`, `read_at/read_by`,
   `archived_at`, `version`): `PATCH /inbox/threads/{id}` assigns (an active member whose role can
   read trade records, else 422), archives and marks read or unread, with `If-Match`. A message that
   arrives after archiving brings the conversation back and makes it unread (computed, so ingest is
   untouched). The list hides archived conversations and gains filters `mine`, `unread`,
   `archived`. Read state per person is left for later (P1).
2. **Reply by hand** (`POST /inbox/threads/{id}/replies`), the manual twin of draft-reply: goes
   through the composer (ADR 0096), from the conversation (`subject_type = message_thread`). The
   conversation must be linked to a party (409 `no_party`); recipients default to the sender's own
   contact record when it has an address on the channel, else the party's primary contact (master
   data, never the sender's address). The last inbound texts go to the scanner as untrusted
   excerpts. A held conversation can be answered by a person (writing to the known contact is how a
   suspicious message is verified); automations still never act on it. Replying marks it read.
3. **Save an attachment** (`POST /inbox/messages/{id}/attachments/{aid}/save {subject}`): the stored
   bytes become a document on any record through the same path as `POST /documents` (sniffed type,
   virus scan, dedupe, subject access); attachments flagged unsafe or not downloaded yet are 409.
   The attachment remembers the document.
4. **Message templates** (`/message-templates`, `settings:manage` to change, anyone who reads
   trade to use): purpose, channel, language, optional record kind, subject (email) and body in
   Jinja2's `ImmutableSandboxedEnvironment` (no file system, no globals, capped output; plain text,
   so no HTML escaping). Merge fields come from a fixed catalogue (`GET
   /message-templates/merge-fields`: company, sender, contact, party, shipment, sales order,
   quotation, invoice, LC, document, today); a template reading an unknown one can't be saved (422
   with the names). WhatsApp templates may name the template WhatsApp approved and its variables.
5. **Rendering never invents**: `POST /message-templates/{id}/render {subject}` fills the fields
   from the record's master data; a field without a value prints `[missing: group.field]` and is
   listed in `missing`. `POST /messages` refuses a message that still has one (422
   `missing_merge_fields`); `{% if shipment.vessel %}` lets a template leave it out.

## Consequences

- Thread assignment emits `inbox.thread_updated`; a notification rule for it (and per-person read
  state) can come with the notifications work (P1).
