# Lessons from review (index)

Rules that came out of reviewed PRs; reviewers check each one. Load only the files whose trigger matches your ticket (area label, *Owns* paths, or what it builds). Each lesson is one rule + one why. Solved problems with full detail live in `docs/agents/LESSONS.md`; add a recurring review finding here as one line in the matching file.

| File | Load when the ticket… |
|---|---|
| `money.md` | handles amounts, currencies, payments, invoices, costing |
| `access.md` | adds permissions, roles, lists/reads with `include_archived`, tasks or assignments |
| `migrations.md` | adds an Alembic migration, a table, or a new subject kind |
| `timers.md` | adds a timer kind, reminder, or extends any kind registry |
| `api-errors.md` | adds or changes a write endpoint, status transition, or error code |
| `packs.md` | is `area:packs` or touches `app/packs/` or `tests/packs/` |
