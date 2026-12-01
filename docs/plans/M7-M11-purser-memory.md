# M7 + M11 · Purser, memory, skills, learning

Scope: the chat assistant (§8.11), semantic and procedural memory, learning from feedback and earned
autonomy suggestions (§10, §11). ADRs 0058-0062. Migration `0026` (down_revision `0015`).

## Tables
`purser_conversations`, `purser_messages`, `memory_items`, `skills`, `skill_versions` (tenant RLS); the
approvals CHECK constraints gain `confirm_memory` and `adopt_rule` (never automatic).

## Endpoints
- `POST/GET /api/v1/purser/conversations`, `GET /purser/conversations/{id}`,
  `GET|POST /purser/conversations/{id}/messages`; live frames on `GET /api/v1/stream`.
- `GET /parties/{id}/memory`, `GET /memory`, `GET /memory/{id}`, `POST /memory/{id}/confirm|reject`.
- `GET|POST /skills`, `GET /skills/{id}`, `POST /skills/{id}/versions`,
  `POST /skills/{id}/versions/{n}/evaluate|activate`, `POST /skills/{id}/rollback`.
- `GET /automations/suggestions`.

## Acceptance evidence (tests)
- M7 five prompts: `tests/integration/purser/test_purser_prompts.py` (fake Claude scripts, seeded
  synthetic workspace, citations checked against tool results; incentives/freight answer "not available").
- M7 injection: `test_planner.py::test_injection_in_retrieved_content_never_causes_the_tool_call_it_asks_for`
  and `test_why_was_exp_0377_delayed_and_the_injection_is_ignored`.
- M11 unconfirmed memories never influence outputs: `test_memory.py::test_proposed_memories_are_never_used`.
- M11 three corrections → one proposed memory with evidence:
  `test_learning.py::test_three_similar_corrections_propose_exactly_one_memory_with_evidence`.

## Demo script
1. `make up && make migrate && make run`; set `ANTHROPIC_API_KEY`.
2. `POST /api/v1/purser/conversations` then `POST .../messages {"content": "What could miss the vessel?"}`
   while `GET /api/v1/stream` is open: `purser.delta` frames, then `purser.message.completed`.
3. Ask "Draft January price list": the answer links the pending approval in `GET /approvals`.

## Not in this build
Receivables, tracking, freight quotes and incentives tools answer `not_available` until M9/M10 wire a
`ReceivablesSource` / `TrackingSource`. Tool use on OpenAI/Gemini (`TODO(verify)`).
