# Brief for every agent building EximFlow

You build ONE GitHub issue (written to `docs/agents/TICKET_STANDARD.md`). The issue wins over this brief; `CLAUDE.md` holds the hard rules. Read only: the issue, this brief, the `docs/lessons/` files for your area (index: `docs/lessons/README.md`), the ADRs and files the issue names. Building blocks: `docs/agents/FOUNDATION.md` (read the bullet you need). No repo-wide exploration.

## Standards
- Production code: validated input, exact money (`Decimal` NUMERIC(18,4) + `currency`) and units, a permission check per role, audit + event on every write, idempotent side effects, paginated lists, no N+1, problem+json errors with copy from `app/core/copy/` (`app/core/copy/<feature>.py` for new strings), OpenAPI summary/tags/response model on every route.
- Every AI action has a manual twin behind a settings toggle. Records are archived (`archived_at`), never deleted. Documents render through compose only.
- Third-party APIs: look up the CURRENT docs before use, pin with `uv add`; if unverifiable, build interface + fake and leave `TODO(verify): <what>`. Synthetic data only. `mypy --strict`, no `Any` at boundaries. Never the word "agent" in user-facing text. Time via `app.core.clock.now()`.

## Layout (ADR 0008)
model → migration → repository (`BaseRepository[X]`) → schemas (`XCreate/XUpdate/XRead`) → service (returns schemas) → `get_x_service` in `app/api/deps/<feature>.py` → thin endpoint module with `router` + `ROUTER_ORDER` (discovered; no `router.py` line). No Postgres enums (`String` + CHECK + `StrEnum`). Copy the `parties`/`products` slices.

## Where you work
Only in your worktree, on `t/<issue#>-<slug>` from `dev`. Edit only *Owns* files. Scratch only in `<worktree>/.scratch/`. Commit in small commits (message ends with the Co-Authored-By line). Never merge or rebase.

## Shared files: one marked block at the end
New features add their own modules and never edit `app/core/copy/__init__.py`, `app/api/deps/__init__.py`, `app/api/v1/router.py` or `app/models/__init__.py` (#799): strings in `app/core/copy/<feature>.py` (ending with `localize_groups(globals())`, so direct imports translate; extending an existing group from a feature module is fine, e.g. `DOCUMENT_TYPES.update(...)`: it is loaded by the package's discovery), providers in `app/api/deps/<feature>.py` (import them from there), an endpoint module with a `router` and `ROUTER_ORDER: Final[int]` (default after all existing; lower it only when a path must match before another), a model module under `app/models/`. In `core/numbering.py`, `timer_handlers.py` and similar append-only files, put all your lines (imports too, as local imports) in ONE `# --- #<issue> <title>` block at the end of the file or of the dict/list you extend. Never insert mid-list. Never touch single-writer files (TICKET_STANDARD §5).

## Migrations
Create exactly the file(s) the issue names with its `revision`; `down_revision` = your branch head. One head on your branch. Run every `tenant_rls_sql("<table>")` statement for tenant tables. Never edit existing migrations.

## Gate
Run the issue's verification commands only (ruff, mypy, import boundaries, its test paths + RLS-all-tables + migration tests, generated-file checks; commit no API plan totals and no `docs/reference/VERIFY.md`, #797). Docker tests run on GitHub's runners, never on the Mac: commit, then `scripts/agents/cloud-gate.sh <the ticket's test paths and -k>` (lint, types, boundaries, generated-file checks, tests/scripts, RLS, migrations, then your tests; paste its PASSED/FAILED line and run URL). Hermetic tests may still run locally. Pipe long output through `tail -60`. Never the full suite. Never modify, skip or xfail an existing test, or weaken a rule; if one conflicts, stop. Write tests for every AC incl. failure paths, permission denials and tenant isolation.

## Decisions and stops
Silent ticket → choose what is safer for data and money, note it under "Decisions I made". Ticket contradicts code/ADR, change needed outside *Owns*, missing dependency, or blocked after 2 attempts → comment on the issue, label `status:blocked`, stop.

## Report format
PR description = `.github/pull_request_template.md`: branch + sha, `Closes #<n>`, AC → test table, tail of every verification command, files outside *Owns*, ids used, decisions, every `TODO(verify)` left, noticed-not-done. Open the PR if your dispatch says so; otherwise write it to `.scratch/PR.md`. Final chat message ≤120 words: status, PR/sha, blockers.
