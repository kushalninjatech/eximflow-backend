# 0002 · Shipment single writer in code; LangGraph only for short workflows

- Status: accepted
- Amended by: ADR 0071 (the coordinator writes four status tracks, a status and a phase instead
  of one stage; derived moves from other modules' facts, ADR 0072)
- Date: 2026-12-01
- Overrides: BUILD_PROMPT §6.2, §8.4 (long-lived `ShipmentGraph`), §8 interrupts that wait on approvals

## Context

The brief made a per-shipment LangGraph thread (Postgres checkpointer, `thread_id = shipment_id`) the only writer of shipment state. Shipments live for weeks. A long-lived checkpoint duplicates state that already lives in Postgres, breaks when graph code changes under an in-flight checkpoint, and makes "resume after an approval three days later" depend on deploy history.

## Decision

1. **Single writer = `ShipmentCoordinator`, plain Python.** Every change to a shipment goes through `domain/shipments/coordinator.py`, which:
   - opens a transaction with `SET LOCAL app.tenant_id`,
   - takes `SELECT … FOR UPDATE` on the shipment row,
   - checks the optimistic `version` column when the caller supplies one (`If-Match`),
   - applies the change through the state machine (`domain/shipments/state.py`) and its guards,
   - writes `domain_events`, `timers` and `outbox` rows in the same transaction,
   - bumps `version`.
   Other workflows send it **proposals** (`ShipmentProposal` typed objects); they never update shipment tables directly.
2. **LangGraph runs short, bounded workflows** (Intake, Extraction, Check, Compose, FollowUp, Requirement, Freight, Collections, ExceptionPlanner, Purser turns). A run finishes in seconds to minutes. Checkpointing is used for retry/resume within a run, not for long waits.
3. **An approval ends a run; it does not pause it.** A workflow that needs a person creates an `approvals` row with the exact payload and finishes. Approving writes the outbox row (and any follow-up proposal) directly. If more AI work is needed after approval, a new short run starts with the approval as input.

## Consequences

- One source of truth for shipment state (Postgres). Concurrency proven with a test that fires concurrent proposals at one shipment.
- Graph code can change freely between deploys; no checkpoint migrations.
- Row locks are held only for the duration of a domain write, never across a model call.
