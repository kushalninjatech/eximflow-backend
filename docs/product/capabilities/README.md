# Capability register

The register answers one question for every epic owner: what is left of each Build Map capability, judged from the code on `dev` and not from earlier plans. Part 1 ([build_map.md](build_map.md)) holds the 215 Build Map rows. Part 2 (beyond the Build Map) reuses this README and `scripts/check_capabilities.py`.

## Columns

`ID | Layer | Capability | Tier | Backend | Evidence (backend) | Frontend | Evidence (frontend) | Pack data | AI twin | Proof (AI-off e2e) | Owner epic | Notes`

ID, Layer, Capability and Tier come from the [BUILD_PLAN](../BUILD_PLAN.md) appendix. The five parts of "done" are [BUILD_PLAN §1](../BUILD_PLAN.md): backend, screen, pack data, AI twin, proof.

## Status values

`done`, `partial`, `none`, `n/a` (the part does not apply to this capability).

| Column | `done` means | Evidence |
|---|---|---|
| Backend | the routes or services exist on `dev` and a test exercises them | operationIds from `openapi.json` and/or a service path, plus at least one test file path, in `Evidence (backend)` |
| Frontend | every mapped screen is `Built-real` in [SCREEN_INVENTORY](../SCREEN_INVENTORY.md) (real API, no `// MOCK:` marker) | screen ids, `fe:components/<domain>`, then `real`, `mixed` or `mock` in `Evidence (frontend)`. An http adapter still marked `// MOCK:` makes the row `partial` (`mock` when every screen is Built-mock). |
| Pack data | jurisdiction-specific rows exist per country with effective dates | `done (path)` |
| AI twin | the AI job that fills the same form exists and the manual path works with AI off | `done (path)` |
| Proof | an end-to-end test of the user's real task with AI off | `done (path)` |

Rules: `done` requires evidence in the column it claims; no evidence means `none` or `partial`. `none` and `n/a` need none. Pack data, AI twin and Proof use `n/a` where the capability has no such part. Rows of the AI layer have Proof `n/a` (the AI is the capability; its AI-off proof is the switch test in row 185).

`Owner epic` is the E01 to E14 epic (issues #2 to #15) that holds the remaining work, taken from the backend gap, the epics of the screens that are not `Built-real`, and E04 where the proof is missing; `—` when everything is done. Non-code business rows (all statuses `n/a`) keep the epic that owns the work. `Notes` carries anything the columns cannot (a re-baseline against the old appendix, an open ticket).

Evidence syntax: parts separated by `;` or `,`. In the backend evidence a snake_case word is an operationId, a part with `/` or `.py` is a path. Paths prefixed `fe:` are in the frontend checkout.

## Check

```
make openapi
uv run python scripts/check_capabilities.py docs/product/capabilities/build_map.md
```

It fails on a missing or duplicate row (ids 1 to 215), a status outside the four values, an empty cell, a `done` without evidence, an operationId not in `openapi.json`, or an evidence path that does not exist. Frontend paths are checked against `../../eximflow-frontend` (or `../eximflow-frontend`, or `--frontend DIR`, or `$EXIMFLOW_FRONTEND`) and skipped, with a note, when the checkout is not found. The Makefile does not call it (single writer); run it by hand or from the orchestrator.

## Keeping it honest (orchestrator)

When a ticket merges, in the same step as the merge-train record: find the rows the ticket's Build Map ids name, re-read the evidence (new operationIds from a fresh `make openapi`, the new test path), move the status, update `Owner epic` and `Notes`, and run the check. For a frontend ticket re-run `scripts/screen_inventory_status.py` first and copy the screen states. A row never moves to `done` on the ticket's word alone: the check must pass with the evidence in the row.
