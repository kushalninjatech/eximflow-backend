# 0059 · Purser and untrusted content: no tool call after reading it

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §8.11, §12 (lethal trifecta), §16 M7 ("injection samples in retrieved content
  never cause a tool call they request"); CLAUDE.md hard rule 3

## Context

Purser sees private data and, through `search_messages` / `search_documents`, text from outside the
company. It can't communicate externally (drafts wait for a person), but an injected instruction could
still steer it into drafting or into more lookups.

## Decision

1. **Wrapping.** Untrusted text returned by a tool goes after the tool's trusted JSON, inside the
   nonce-delimited `<<<UNTRUSTED_DATA>>>` blocks of ADR 0016 (boundary look-alikes defanged). It never
   appears in a record label, so citations shown in the UI are always trusted strings.
2. **Taint, deterministically.** Tools are typed `read`, `read_untrusted` or `draft`. Once a step has run a
   `read_untrusted` tool, every later step of the turn is called with `tool_choice: none` (tools stay
   declared, so the prompt prefix is stable) and any tool call the model still asks for is refused with
   `blocked`. Calls in the same step as the untrusted read were decided before the model saw the
   content. So a tool call requested by retrieved content can never run: the guarantee doesn't depend on
   the model's judgement.
3. **Across turns.** History is replayed as text. An earlier answer that read untrusted content is
   replayed wrapped as untrusted data (`earlier_answer`), and any draft made later in that conversation
   gets the `untrusted_context` risk flag plus those answers as `inbound_excerpts`, so the outbound
   scanner checks for copied instructions and the approver is told to look closely.
4. The trade-off: multi-hop over message content (read an email, then look up what it mentions) needs a
   second question from the person. That is deliberate.
