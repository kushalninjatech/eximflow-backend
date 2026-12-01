# 0058 · Purser: the planner, tool use through our port, drafts into Approvals

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §6.1, §8.11, §16 M7; extends ADR 0013 (router), 0026 (approvals)

## Context

Purser is the only open-ended loop in EximFlow. It needs native tool use and streaming, but ADR 0013
deliberately gave the provider port no tools parameter so that readers can never act.

## Decision

1. **A separate port method.** `LLMProvider.stream_turn(request, tools, *, tools_enabled)` streams text
   and ends with `TurnEnd` (tool calls asked for + the assistant message to append). `complete_structured`
   and `stream_text` stay tool-free; readers call `ModelRouter.run`, which can't reach `stream_turn`.
   - Anthropic (anthropic 2.15.0, verified against the current Claude API docs): `messages.stream(...,
     tools=[{name, description, input_schema}], tool_choice={"type": "auto" | "none"})`, `text_stream`,
     then `get_final_message()` and its `tool_use` blocks. Forced tool choice (`any`/`tool`) is rejected
     by Claude Opus 5.5, so it is never used. Thinking is always on for Opus 5.5: the final message's
     blocks are echoed back unchanged within the turn (`ProviderBlocksPart`). Earlier turns are replayed
     as plain text. `TODO(verify)`: that text-only replay passes the preserved-thinking history check for
     accounts created after 2026-08-31.
   - OpenAI, Google, Jev raise `ProviderRejectedError` (`TODO(verify)`: their tool-use APIs), and
     `ModelSpec.supports_tools` keeps them out of planner candidates. `FakeLLMProvider` scripts tool calls,
     including callables that read earlier tool results.
2. **Router.** `ModelRouter.plan_turn` serves only `mode: planner` tasks. One `ai_runs` row per step;
   rate limit, daily budget (fail closed), circuit breaker and fallback-before-first-token as for chat;
   redaction also covers tool results. Task `purser_planner`: frontier tier, Claude Opus 5.5 then
   Sonnet 5.5, effort medium, prompt `purser_planner/v1`.
3. **Planner** (`app/ai/purser/planner.py`): step limit (`PURSER_MAX_STEPS`, 6) and per-answer budget
   (`PURSER_MAX_TURN_COST_USD`, 2.00) on top of the tenant's daily budget. The model only asks; the
   planner runs a tool only if it is offered to this person (role permissions ∩ skill allow-list) and
   its typed input validates (`extra="forbid"`, enums, UUIDs, bounded strings). The toolbox re-checks the
   permission and runs each call in its own short tenant transaction.
4. **Tools** (`app/ai/purser/tools.py`, `app/services/purser/toolbox.py`). Read: `search_shipments`,
   `get_shipment`, `list_cutoffs`, `get_party`, `query_metrics`, `get_receivables` (finance only),
   `get_tracking`, `search_documents`, `search_messages`. `query_metrics` picks a metric from a closed enum
   mapped to fixed, parameterised queries; the model never supplies SQL. Modules not in this build
   (payments, tracking, freight quotes, incentives) answer with a typed `not_available`.
   Draft: `draft_message`, `draft_document`, `draft_quotation`, `propose_rule`, `propose_memory`. All go
   through `ApprovalService.propose` with automation `purser` and the `chat_draft` risk flag, so they
   always wait for a person whatever the autonomy policy. Recipients are a party id plus a contact from
   master data; prices come from quotations on record. Nothing sends, pays, files or deletes.
5. **Two internal action types**, `confirm_memory` and `adopt_rule`, are NEVER_AUTOMATIC decisions with
   `applies_internally`: approving one runs a registered `ApprovalApplier` in the approval's own
   transaction (no outbox item; nothing leaves the company). `adopt_rule` also requires
   `settings:manage`, `confirm_memory` requires `master:write`. Migration 0026 rewrites the four
   approvals/policies CHECK constraints with the new values (the lead must keep these lists in sync if
   another branch adds action types).
6. **Citations.** The model cites `[[type:id]]`. Only records a tool returned in this turn (or confirmed
   memories given to it) are kept; other markers and bare unknown UUIDs are removed and stored in
   `purser_messages.rejected_citations`.
7. **Streaming and storage.** `POST /purser/conversations/{id}/messages` runs the turn and returns the
   stored answer. Text and tool progress go live on `/api/v1/stream` as `purser.delta` / `purser.tool`
   frames addressed to the asking person (`audience_user_ids`), not persisted; the domain event
   `purser.message.completed` is persisted and replayable. No transaction is held across a model call.
   Conversations are per person (RLS for the tenant, the service for the owner).

## Consequences

- Purser works only on Claude until another adapter implements `stream_turn`.
- Adding an action type means updating the CHECK constraints in a new migration.
