# 0268 · AG4: external systems and other AIs (switch, actions, tables, URL guard)

- Status: accepted
- Date: 2026-12-09
- Extends: ADR 0080 (AI feature switches), ADR 0210 §9 ("external systems" table) and §13,
  ADR 0212 (shadow mode), ADR 0213 (earned autonomy), ADR 0006 (no Postgres enums, forced RLS),
  ADR 0147 (outbound webhook URL safety)
- Ticket: #138 (epic E05), wave AG4 base. The plan (`docs/plans/AI-agentic.md` §5–6, "AG4") called
  this ADR 0218; 0268 was the free id. Every AG4 ticket (#152, #154, #156, #157, #158) appends to it.

## Context

Wave AG4 connects EximFlow to other systems and other AIs: the customer's own AI clients over our
MCP server (#152), partners' MCP servers we call (#154), A2A with counterparts' AI systems (#156),
carrier booking APIs (#157), and the red team that gates all of it (#158). They run in parallel on
disjoint files, so the shared contract lands first: one migration (0612), the value sets, the
switch, two never-automatic actions, the thread channel and a pure outbound-URL guard. No route,
service, client, outbox handler or applier is added here.

## Decision

1. **Switch and automation key `external_agents`** ("Connected AI systems"; manual twin: "Use the
   web app, or email or WhatsApp the same party"). Not in `SHADOW_FEATURES` (no shadow runs).
   The meter `external_agent_calls` already pauses it (`app/core/ai_usage.py`).
   - **The deployment flag `AI_EXTERNAL_AGENTS_ENABLED` defaults to `false`.** Nothing in AG4 is
     switched on for a customer until the red-team ticket (#158) passes, and eval gates are
     report-only at runtime (`app/ai/evals/gates.py`), so the deployment flag is the only real
     switch. Precedent: `AI_DOCUMENT_DRAFTING_ENABLED`. A workspace can't turn it on beyond that
     (409 `ai_feature_unavailable`).
   - `AUTOMATION_ACTIONS[external_agents]` = `send_message`, `send_buyer_update`,
     `send_document`: replies to a party's AI system over channel `a2a`.
2. **Two never-automatic actions** (`NEVER_AUTOMATIC`, and both DB defence-in-depth CHECKs
   `ck_approvals_auto_only_when_allowed` and `ck_autonomy_policies_never_automatic`, rewritten
   from their live definitions as migration 0498 did):
   - `submit_booking_request` ("Send a booking request to the carrier"): affects money (it commits
     freight), a decision, carried out by the outbox kind `approval.submit_booking_request`
     (#157). It joins the Logistics desk's actions (ADR 0456). Booking requests need no table:
     `bookings.status` and `bookings.booking_request_ref` already hold them.
   - `verify_agent_endpoint` ("Confirm a party's AI system address"): a decision applied inside
     our database; its `ApprovalApplier` comes with #156. Only it sets an endpoint `verified`.
   - Phone tiers (ADR 0210, ADR 0463): `submit_booking_request` is tier B, `verify_agent_endpoint`
     tier C; the owner-channel work applies that.
3. **Thread channel `a2a`** on `ThreadChannel` (`message_threads.channel`, `messages.channel`)
   and on the approvals channel CHECK, **not** on `app/core/constants.py::Channel`. `Channel` also
   types party and contact `preferred_channel`, follow-up steps, deliveries and compose bodies;
   widening it would offer `a2a` in forms before any A2A sender exists. `APPROVAL_CHANNELS`
   (`approval_constants.py`) is every value `approvals.channel` may hold; #156 decides how its
   outbox envelope types the channel. Note for #156: `intake_graph.py` maps every non-email
   thread channel to WhatsApp; it must learn `a2a` before the first A2A thread exists.
4. **Risk flags** `external_client_draft` ("Drafted by an AI tool connected to your account: check
   it") and `agent_channel` ("Exchanged with a party's AI system: check it"). Approvals have no
   CHECK on `risk_flags`. Any risk flag routes to a person (`decide_route`).
   - **MCP drafts (#152) are recorded under automation `purser`**, not `external_agents`: they come
     from the Purser toolbox, which may propose any action, and always carry
     `external_client_draft`, so a person approves every one.
   - **`agent_channel` guidance (#156):** raising it on every A2A reply would mean status updates
     to a party's AI could never earn autonomy (gate row 4). #156 decides when it raises the flag
     (for example on a first exchange, a changed card, or content beyond the disclosure profile)
     and records the rule here.
5. **The "a2a only" rule:** every approval under automation `external_agents` has channel `a2a`.
   `approval_service.py` is outside #138, so #156 enforces it in its service.
6. **Tables** (migration 0612; tenant tables under forced RLS; no column holds a secret):
   - `mcp_client_grants`: a member's (`membership_id`, CASCADE) own AI client (`client_id`,
     `client_name`), with `scopes` ⊆ `mcp:read`, `mcp:draft`, `mcp:read_external_content` (at
     least one), `last_used_at`, `revoked_at`; one live grant per member and client.
   - `partner_connections`: a partner's MCP server, addressed to a party in master data
     (`party_id`, RESTRICT, ADR 0210: "addressed to an endpoint held in master data"); `kind`
     `mcp`; https `base_url` (one live connection per URL); `auth_ref` is a secret-manager key or
     connected-account id, **never a token**; `tools` is a JSON array of
     `{name, schema_hash, state}` (`approved`, `changed`, `not_allowed`, `write_never`), validated
     by #154; `status`; archived, not deleted.
   - `partner_connections.party_id` and `party_agent_endpoints.party_id` are single-column
     foreign keys, and foreign-key checks ignore RLS: #154 and #156 must confirm the party belongs
     to the same workspace (load it through the tenant-scoped repository) before writing the id.
   - `party_agent_endpoints`: a party's AI system (`party_id`, RESTRICT); https `url` (one
     non-rejected endpoint per URL); `agent_card` with its SHA-256 `card_hash` (both or neither);
     `skills` ⊆ `request_quotation`, `shipment_status`, `document_request`;
     `disclosure_profile` (a JSON object, `{}` = share nothing beyond the minimum; #156 owns its
     shape); `status` (`pending`, `verified`, `rejected`, `suspended`), with `verified_at` required
     when verified and `verified_by` (users, SET NULL).
   - `a2a_tasks`: one A2A task per endpoint, direction and remote id; our snake_case `state`
     names (#156 maps them to the A2A 1.0 wire values); `thread_id` (SET NULL); `payload_hash`.
   - `external_call_logs`: append-only (no `updated_at` or version; no repository updates or
     deletes it); `connector_type` (`mcp_grant`, `partner`, `a2a`) and `connector_id` with no
     foreign key (the log outlives the connector); `tool`; `status` (`ok`, `denied`, `error`,
     `rate_limited`, `blocked`); `latency_ms` ≥ 0; `error_code`, so the log screen can say why.
7. **Outbound URL guard** `app/core/url_guard.py` (pure; SSRF). https only (http only with
   `allow_private`, development and tests); no userinfo; a valid port. The host is normalised as
   HTTP clients do (IDNA UTS-46 mapping, trailing dot dropped: `ⓛocalhost` and `localhost。` are
   `localhost`), then refused when it is localhost, `*.localhost`, `*.local`, `*.internal`,
   `metadata.google.internal`, a single label (`metadata`: search domains make it internal) or an
   IPv4 shorthand (`127.1`, `2130706433`, `0x7f.1`, `017700000001`: any host whose last label is
   numeric). An IP-literal host must be public. Address rules reuse
   `webhook_delivery.is_public_address` (ADR 0147). DNS resolution is injected:
   - validators call `check_outbound_url(url)` without a resolver;
   - clients call `resolve_outbound_url(url, resolver=…)` at connect time. It resolves the
     normalised host once, refuses no answer (`unresolved`) or any non-public answer (`private`),
     and returns the URL with **the exact addresses it checked**.
   - **Pinning:** a client must connect to one of the returned addresses, sending the original
     host as `Host` and TLS SNI (and verifying the certificate for that name), and must never
     resolve the name again (DNS rebinding). That is #154's and #156's job (and #157's for carrier
     URLs it stores).
   - Every outbound URL stored in these tables passes the guard in the owning ticket's validators
     and clients; the DB CHECK only enforces `https://`.
8. **Migration 0612** widens every CHECK other modules extend from its live values and removes
   only its own on downgrade. The downgrade refuses (`RuntimeError` naming the table) while any
   approval, message thread or message uses an added value: approvals are kept by RESTRICT keys
   (`outbound_messages.approval_id`, `approvals.autonomy_policy_id`) and deleting them would
   destroy sent-message history. Otherwise it drops the tables and deletes only the settings rows
   (`ai_feature_settings`, `autonomy_policies`) that use the added values.
9. **No AI task is added**, so the low-cost routing rule (ADR 0013 Amendment 2) does not apply.

## Customers' own AI clients over MCP (#152)

Filled in by #152.

## Partner MCP connections (#154)

Filled in by #154. Pins connections to the checked address; re-approves a tool whose
`schema_hash` changes.

## A2A with counterparts' AI systems (#156)

Filled in by #156: the disclosure profile's shape, when `agent_channel` is raised, the "a2a only"
rule, the `verify_agent_endpoint` applier, the A2A wire-state mapping and `intake_graph` for `a2a`.

## Carrier booking requests (#157)

Filled in by #157: the `approval.submit_booking_request` outbox handler.

## Red team (#158)

Filled in by #158: the gate that must pass before `AI_EXTERNAL_AGENTS_ENABLED` is turned on for a
customer.

## Consequences

- One more row on the AI switches screen, off for the deployment; `openapi.json` gains enum values
  for `AIFeature`, `AutomationKey`, `ActionType` and `ThreadChannel`, and the frontend regenerates
  its types.
- The AG4 tickets build on these table, column and enum names, `check_outbound_url` and this ADR;
  changing any of them needs the orchestrator.
- The machine key `external_agents` contains the word "agent". It is a key, never shown to users;
  every label shown for it says "AI system" or "AI tool".
