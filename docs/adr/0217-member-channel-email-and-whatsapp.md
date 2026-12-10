# 0217 · Member channel: email arrives by itself, WhatsApp arrives through members, nudges and confirmations

- Status: proposed (owner direction 2026-12-03; owner decided §12 #1, #3 and #4 on 2026-12-03; #2 waits for counsel)
- Date: 2026-12-03
- Decides: how the work customers do in email and WhatsApp reaches EximFlow in v1; the AG3
  "owner channel" (ADR 0210 §7) becomes a channel for every member
- Amends:
  - ADR 0210 §7: the WhatsApp channel is for every member, not only owners and approvers; it also
    carries forwarded work and nudges;
  - ADR 0210 §14 #2: the provider choice covers the one EximFlow number only;
  - ADR 0035 §1 and BUILD_PROMPT §8 ("Email and WhatsApp via Composio"): in v1 a workspace does not
    connect its own WhatsApp number. The Composio WhatsApp code stays, unused by default (§10);
  - `docs/plans/AI-agentic.md` AG3 (scope in §11).
- Builds on: ADR 0016, 0026, 0027, 0035, 0058, 0059, 0080, 0108, 0210, 0211

User-facing names follow hard rule 7: "EximFlow on WhatsApp", "AI", "Suggested by AI". "Agent"
is internal only.

---

## 1. Context

How customers actually work (owner, 2026-12-03):

- Owners and staff use their **personal numbers in the regular WhatsApp app** for office work,
  mixed with family chats.
- About half the work happens in **WhatsApp groups** with buyers, forwarders, customs brokers,
  transporters and suppliers. For some customers it is all of it.
- Counterparties will not change how they work. EximFlow must fit around WhatsApp as it is.

What Meta allows (checked 2026-12-03; sources in §13):

| Need | Official way |
|---|---|
| Read a regular personal WhatsApp | None |
| Read existing groups | None |
| Read a WhatsApp Business app number, 1:1 only | Coexistence (no groups) |
| Be a member of a group | Only groups our own API number creates, needs an Official Business Account (green tick), at most 8 people, people join by invite link |
| Receive what someone sends to our number | Yes, always |

What others do (research, 2026-12-03). No product captures WhatsApp groups officially and
completely. There are four approaches:

1. **QR-linked device** (Periskope, TimelinesAI, Whapi, Unipile). Captures everything, groups
   included. It breaks WhatsApp's terms, numbers get banned, and WhatsApp now warns users at link
   time.
2. **Official business numbers** (LeapXpert, Global Relay, Wati). Allowed, but no normal groups.
3. **Modified WhatsApp clients** (TeleMessage, owned by Smarsh). Breached in May 2025; archived
   group chats leaked.
4. **On-phone capture** (Smarsh "WhatsApp Phone Capture for Android"). Partial and Android-only,
   in a grey area.

The one path that is official, works on personal numbers and in groups, and needs nothing from
counterparties: **members send what matters to EximFlow.** This ADR makes that path cheap enough
for staff to actually use, and makes EximFlow ask for what it is missing.

## 2. Decision in one page

1. **Two inputs.**
   - **Email is proactive.** Each member's mailbox, and any shared mailbox, is connected through
     Composio (ADR 0035). Every email arrives by itself.
   - **WhatsApp is reactive.** Members forward, type, speak or share to **one EximFlow WhatsApp
     number**, and EximFlow acts on it.
2. **Composio connects, it never decides.** Mail comes in as data through triggers. Models never
   get Gmail or Outlook as tools (no Composio MCP tool calling). Sending goes only through approval
   and the outbox (§3).
3. **One EximFlow number per cell, for every member.** A member links their own phone with a code
   sent by WhatsApp. Messages from that phone are that member, with that member's role and limits (§4).
4. **What a member writes is an instruction; what a member forwards is untrusted content.** Their
   own words go to the planner. Forwarded messages, files and voice notes go to tool-less readers
   (§5).
5. **Changes need a tap by default.** Each member can choose to have *simple* changes save straight
   away with Undo, within what the workspace allows. Money, parties, commitments, anything outward,
   and anything taken from forwarded content always need a tap (§6).
6. **Outward actions use approval cards** (tiers A/B/C from ADR 0210 §7). EximFlow sends email.
   EximFlow cannot post into a group or send from a personal number, so WhatsApp replies are drafted
   for the member to send (§7).
7. **Nudges.** The desks know what is due and who is responsible. EximFlow asks that member, with
   buttons. Every nudge is always shown in the portal. Each member chooses whether it also comes by
   WhatsApp, email or both (§8).
8. **Group history comes in as chat exports** shared to the EximFlow number or uploaded, with
   duplicates removed (§9).
9. **Other ways of capturing chats sit behind one connector and need their own ADR**
   (coexistence, an office phone, read-only QR link, Groups API). None is in v1 (§10).

## 3. Email (proactive)

- **Mailboxes.** A workspace may connect many mailboxes. A member connects their own; an admin
  connects shared ones (`docs@`, `accounts@`).
  - `integration_connections` gains `connected_by_user_id` and `scope` (`personal|shared`).
  - A member sees and disconnects their own personal mailbox.
- **Personal mail in a work mailbox.** A member can exclude senders, domains or (Gmail) labels from
  their mailbox (`mailbox_exclusions`). Excluded mail is acknowledged and not stored. Intake treats
  the rest as it does today (ADR 0049).
- **No model drives Composio.** The integration is the port in `app/clients/composio/`, called by
  code:
  - ingest through triggers;
  - sending through the outbox handler after approval (ADR 0027, 0040).
  - Composio's MCP server, or any setup where a model chooses to call `GMAIL_*` or `OUTLOOK_*`
    tools, is rejected. A model reading an untrusted email must never hold a tool that sends or
    searches mail (ADR 0059, the "lethal trifecta").
- **Autonomy.** Email is the only outward channel where EximFlow sends on its own, so the autonomy
  gates in ADR 0210 §5 apply to email sends in v1.

## 4. The EximFlow number

- **One number per cell.** It is EximFlow's platform account, not a workspace connection. It sits
  behind `app/clients/member_whatsapp/{base,<vendor>,fake,factory}.py` (renamed from
  `owner_whatsapp`).
  - The vendor is **Meta's WhatsApp Cloud API directly** (owner, 2026-12-03, §12 #1), not
    Composio and not a reseller. The adapter is `app/clients/member_whatsapp/meta_cloud.py`.
- **Linking.** Any member can link a phone under Settings → WhatsApp:
  - a code is sent over WhatsApp and the member enters it;
  - this creates `user_channels` (global, per user: E.164 number, `verified_at`, opt-in,
    locale, active workspace).
  - Linking is the opt-in WhatsApp requires for messages we start.
  - A person in several workspaces switches with a button. The active workspace is shown at the
    top of every reply.
- **Identity.** A message is attributed to a member only if it comes from a verified number.
  - Messages from unlinked numbers get one reply explaining how to link, and nothing else. They
    are not stored.
  - A number change, or a re-registration reported by the provider, suspends the link for 24 h
    and asks the member to re-link on the web (as in ADR 0210 §7).
- **Policy.** Answers are limited to the workspace's own records, and the assistant refuses
  general chat. This is the "ancillary AI" reading of Meta's terms §4.7. More members now use the
  number every day, so counsel's review (ADR 0210 §14 #2) covers this wider use.
- **The 24-hour window.**
  - A member's message opens a window, and replies inside it are free.
  - Nudges, digests and approval cards sent outside a window use pre-approved utility templates:
    `item_due`, `approval_waiting`, `daily_brief`, `deadline_alert`.
  - Each template send is a platform cost recorded per workspace under the meter `channel_messages`.
    In v1 it is included in the subscription and not billed (§12 #3).

## 5. What members send, and how each is treated

Each incoming WhatsApp message is stored in `messages` with channel `whatsapp_member` (new
`MessageChannel` value), `sent_by_user_id` and `forwarded` (from the provider's forwarded flag).

| A member sends | Treated as | Provenance | Goes to |
|---|---|---|---|
| Their own text ("Al Noor confirmed 20 MT more for January") | An instruction | `person` for the intent; the AI's reading of it is AI output | Purser with the `member_whatsapp` skill: member permissions, taint rule (ADR 0058, 0059) |
| Their own voice note | An instruction, flagged `voice_origin` | as above | `voice_transcribe`, then as text |
| A **forwarded** message (a group or client message) | Untrusted content | `ai_untrusted_input` | Intake readers (ADR 0049) → typed output, linked to a record |
| A file (PDF, image, spreadsheet) | Untrusted content | `ai_untrusted_input` | Document reading (ADR 0046), filed to a record |
| A forwarded voice note | Untrusted content | `ai_untrusted_input` | Transcribed, then intake as text |
| An exported chat (.txt or .zip) | Untrusted content | `ai_untrusted_input` | Chat import (§9) |
| A question ("what's pending for Al Noor?") | A question | — | Purser read tools; answer with record links |

Rules:

- **Forwarded content has no sender.** WhatsApp does not pass on the original author.
  - The record is found from references in the text (BL, container, invoice, PO, our numbers,
    ADR 0050).
  - When there is no confident single match, EximFlow asks: "Which record? [SH-0107]
    [SH-0112] [Other]".
  - A party is never created, and a contact never added, from forwarded content (hard rule 3).
- **Instruction plus content.** A member may write "this is from Maersk, BL draft" and then
  forward the message.
  - The member's text may name the record or the party.
  - The forwarded content is still read only by readers. Nothing in it can choose an action,
    a recipient or an amount.
  - Messages from the same member within 60 s are grouped into one item.
- **Every item is acknowledged** in the chat within seconds, for example "Filed to SH-0107 ✓" with
  [Change] [Not business]. "Not business" deletes the stored content and records only that an
  item was discarded.
- **Media** is copied to object storage at once (the provider's media URLs expire in about
  5 minutes), with hash and size limits as in ADR 0108 §8.

## 6. Changes to records: confirm by default, auto-save by choice

- **Default: every change is read back.** "I understood: SH-0107 seal number 448812.
  [Confirm] [Edit] [Cancel]".
  - Confirm is a signed single-use button (as for approvals, ADR 0210 §7). **Free text never
    confirms.**
  - The confirmed change is the member's own act: audit actor is the member, with
    `source = whatsapp_member` and the `ai_run_id` that read the instruction.
- **Preference `channel_auto_save`**, per member: `always_confirm` (default) or `simple`.
  - With `simple`, an eligible change saves at once. The reply shows what changed, with [Undo]
    valid for 24 h.
  - The workspace setting `ai_workspace_settings.channel_auto_save_allowed` (default `true`) is
    the ceiling. With it off, every member gets `always_confirm`.
- **Eligible for `simple`** (`CHANNEL_AUTO_SAVE_ELIGIBLE` in code, changed by review). Each must
  come **only from the member's own words**, never from forwarded content:
  - filing a message or file to a record;
  - notes and comments;
  - adding or completing a task on a record the member can edit;
  - container and seal numbers that pass their validators (ISO 6346 check digit; seal format);
  - ticking a milestone that has no money or document consequence ("cargo ready", "gated in").
    These go through `ShipmentCoordinator` as the member.
- **Never eligible:**
  - anything `affects_money`;
  - party, contact or bank data;
  - commitments (price, quantity, dates, Incoterm, payment terms);
  - finalising or sending a document;
  - deleting, archiving or cancelling;
  - anything outward;
  - anything a reader took from forwarded content.

  Values read from forwarded content become `apply_record_change` proposals (ADR 0211), approved
  as tier A or B.

## 7. Outward actions

- **Approval cards** in the chat, with the tiers in ADR 0210 §7:
  - A: button;
  - B: step-up on web or app;
  - C: never from the phone.

  The member's role and approval limits apply. `decided_via = whatsapp`.
- **Email** to a party is sent by EximFlow through the outbox, from the connected mailbox, after
  approval.
- **WhatsApp to a party** cannot be sent by EximFlow in v1: we cannot post into a group or send
  from a member's personal number. The card offers:
  - **[Copy for WhatsApp]**: the text, ready to paste into the group or chat;
  - **[Open in WhatsApp]**, when the contact has a phone number in master data: a click-to-chat
    link (`https://wa.me/<number>?text=…`, `TODO(verify)` current behaviour) with the text
    filled in. The member presses send.
  - After that the item asks "Sent? [Yes] [Not yet]". [Yes] records a `manual_send` log entry
    on the record, which the desks read as done.
- **Consequence:** there is no automatic WhatsApp to parties in v1. "Act, then tell me" applies
  to email only.

## 8. Nudges

- **What.** A nudge is a question to the member responsible for a due open item, with buttons,
  for example:

  > SH-0107: BL draft due today (docs cut-off tomorrow 18:00). Did the forwarder send it?
  > [Received – forwarding now] [Not yet – draft a chaser] [Snooze 4 h] [Not mine]

  - **Received** waits for the forward and files it.
  - **Not yet** gives the desk a `send_reminder` candidate.
  - **Not mine** asks who it belongs to and reassigns the item.
- **Where they come from.** A desk's open items (ADR 0211) with `responsible_user_id` and
  `due_at`, through the `AskPerson` candidate. The candidate gains `delivery = nudge` and a fixed
  set of answer buttons, each mapped to a candidate the desk already offers.
  - The items and the wording are deterministic (templates), so **nudges are not an AI feature**
    and keep working with AI off (they are the manual twin's reminders).
- **Portal: always.** Every nudge appears in the Next steps panel (screen AI-10) and in
  notifications, whatever the member's settings. The portal is the complete record.
- **Delivery, per member** (`member_channel_prefs.nudge_delivery`): `whatsapp`, `email`, `both`
  or `portal_only`.
  - Default: `whatsapp` when a phone is linked, otherwise `email`.
- **Limits:**
  - at most 5 nudges per member per day (`nudge_daily_max`); the workspace sets the maximum,
    and the member may lower it;
  - quiet hours in the member's time zone;
  - due items for the same member within 30 min are bundled into one message;
  - the same item is not nudged twice within 12 h;
  - the cap counts messages, not items.
- **Escalation is not in v1.** An item past due appears in the owner's daily brief, which already
  exists (ADR 0210 §7).

## 9. Chat import (groups and history)

- **How a member gets it in.** "Export chat" in WhatsApp (with or without media), shared to the
  EximFlow number, or uploaded on a record or in the inbox.
- **Parsing.** `app/services/chat_import/`. The export's line format differs by phone OS and
  locale (`TODO(verify)`: a fixture per OS × three locales from synthetic chats). Each line becomes
  a message with group name, sender display name, time and text. Media files are matched by file
  name.
- **Duplicates** are removed on a hash of (chat name, time to the minute, sender display name,
  text), so re-exporting the same group every few days adds only new lines.
- **Treatment.**
  - Every imported line is untrusted content and goes through intake.
  - Sender display names are matched to contacts only as a *suggestion*, never as identity.
  - The import is bound to the record the member chose, or linked by references.
- **Privacy.** Members choose what to export. The import screen shows the chat name and message
  count before anything is read, with [Import] [Cancel].

## 10. Other ways of capturing chats: one connector, each needs its own ADR

`app/services/conversation_sources/` defines a `ConversationSource` port. Every source produces
the same `messages` rows and provenance, so intake and the desks do not know which source a
message came from.

| Source | v1 | Status |
|---|---|---|
| `email_composio` | yes | ADR 0035 |
| `member_forward` (§5) | yes | this ADR |
| `chat_export` (§9) | yes | this ADR |
| `coexistence` (a company WhatsApp Business app number connected to the API; 1:1 only) | no | Official. Candidate for the first upgrade |
| `office_phone_capture` (Android app on a company phone that is a member of the groups; reads on the device) | no | Needs a one-week capture test and counsel's review of WhatsApp terms and DPDP |
| `linked_device_readonly` (QR link, read-only, a separate office number only) | no | Against WhatsApp's terms. Only with the owner's and counsel's written acceptance; never on a member's own number |
| `groups_api` (groups our number creates) | no | Needs an Official Business Account; at most 8 participants |
| `composio_whatsapp` (a workspace's own WhatsApp Business API number) | no | Code from ADR 0035/0108 stays; off by default |

Modified WhatsApp clients are rejected outright (the TeleMessage breach, §1).

## 11. Switches, meters, data, and changes to AG3

**Switches (ADR 0080).**

- The channel itself is not an AI feature. With all AI off:
  - linking, approval cards for proposals people started, and nudges still work;
  - forwarded items land unfiled in the member's "From WhatsApp" list in the portal, and the
    member files them by hand;
  - instructions get the reply "AI is off; open the portal".
- Feature keys used:
  - `smart_inbox` (forwards, chat import);
  - `document_reading` (files);
  - `purser` (instructions and questions);
  - `voice_notes` (transcription).

**Meters (ADR 0214).**

- `messages_analysed`: each forwarded or imported message that is read;
- `document_pages_read`: files;
- `assistant_questions`: instructions and questions;
- `voice_minutes`: voice notes.
- `channel_messages` (new): each WhatsApp template message EximFlow starts (nudge, digest, approval card, alert outside the 24-hour window), with Meta's cost. Recorded from v1, not billed in v1 (§12 #3).
- Replies inside the window and acknowledgements are not metered.

**Data.**

- `user_channels` is global. Everything else carries `tenant_id` with RLS.
- Forwarded and imported content is tenant data, kept like other messages.
- The customer company is responsible for what its members forward, under its agreement with us
  (DPDP and GDPR: we are the processor). Counsel to confirm (§12 #2).

**AG3 changes** (`docs/plans/AI-agentic.md`):

- AG3.1 `owner-whatsapp` becomes `member-whatsapp`: every member, the identity rules in §4, and
  intake of forwards and files in §5;
- new AG3.6 `channel-confirmations-and-nudges`: §6 and §8;
- new AG3.7 `chat-import`: §9;
- `mailbox-per-member` (§3) joins AG3;
- migration 0125 adds:
  - `member_channel_prefs.nudge_delivery`, `nudge_daily_max` and `channel_auto_save`;
  - `ai_workspace_settings.channel_auto_save_allowed`;
  - `integration_connections.connected_by_user_id` and `scope`;
  - `mailbox_exclusions`;
  - `chat_imports`;
  - `MessageChannel` `whatsapp_member`.

## 12. Decisions only the owner can make

| # | Decision | Decided (2026-12-03) or recommendation |
|---|---|---|
| 1 | Provider for the EximFlow number | **Decided: Meta's WhatsApp Cloud API directly**, one number per cell. Our own Meta business portfolio, business verification and template approvals. Not Composio, not a reseller |
| 2 | Legal read (open) | Counsel on Meta §4.7 for wider member use, on members forwarding third parties' messages (DPDP, GDPR), and the data processing terms customers sign |
| 3 | Who pays for WhatsApp template sends | **Decided: included in the subscription for now.** Every send is still recorded per workspace under the meter `channel_messages` (ADR 0214), with Meta's cost, so it can later be passed on to the workspace as an allowance plus overage without a schema change |
| 4 | Nudge defaults | **Decided:** 5 per member per day, quiet hours 20:00–08:00 local, bundling on |

## 13. Consequences

- **Gained:**
  - official and buildable now;
  - no risk of a ban on any customer's number;
  - works with personal numbers and inside groups, because members bring the content;
  - counterparties change nothing.
- **Lost:**
  - coverage depends on members; nudges reduce the gap but do not close it;
  - no automatic WhatsApp to parties in v1;
  - group capture is partial until a source in §10 is adopted.
- **AG3 grows** by nudges, confirmations, chat import and per-member mailboxes. Meta must approve
  four utility templates per language.
- **Rejected alternatives:**
  - a company WhatsApp number per employee as the main path: official, but no groups, and it
    asks counterparties to change numbers. It may return as "company lines" (P2);
  - a QR-linked device on members' own numbers: against WhatsApp's terms, a ban risk, and
    family chats;
  - modified WhatsApp clients;
  - models calling Gmail or Outlook tools through Composio MCP.

## 14. Sources (read 2026-12-03)

- Meta, Groups API: https://developers.facebook.com/documentation/business-messaging/whatsapp/groups/
- Coexistence limits: https://dualhook.com/whatsapp-coexistence-limitations, https://www.instantreply.co/blog/whatsapp-coexistence-what-actually-syncs-2026
- Groups API and the Official Business Account: https://kapso.com/blog/whatsapp-groups-api-state-2026
- Periskope (QR-linked, groups): https://docs.periskope.app/get-started/best-practices
- TimelinesAI (QR-linked, safety warning): https://help.timelines.ai/en/articles/12952308-whatsapp-safety-warning, https://timelines.ai/perspectives/qr-vs-coexistence-vs-waba
- Compliance capture: https://www.deepview.com/which-whatsapp-compliance-platforms-offer-native-capture-in-2026/, https://docs.smarsh.com/docs/whatsapp-phone-capture-for-android-release-notes
- TeleMessage breach: https://techcrunch.com/2025/05/05/telemessage-a-modified-signal-clone-used-by-us-govt-officials-has-been-hacked/
- WhatsApp FAQ on receiving volume: https://faq.whatsapp.com/5957850900902049/
