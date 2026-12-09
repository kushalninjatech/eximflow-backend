# Lessons: migrations

- **New subject kinds go into every subject CHECK, including `desk_cases`, by reading the live CHECK values from the catalog** (see migration 0461), and into `app/core/subjects.py` + `app/repositories/subjects.py`. Why: hard-coded CHECK lists silently dropped other tickets' kinds (#236).
- **Use exactly the reserved `revision`; `down_revision` = your branch head; one head.** Why: the lead re-chains parallel migrations after merge.
- **Tenant tables run every `tenant_rls_sql("<table>")` statement; reference tables use `reference_table_sql`.** Why: `test_rls_all_tables.py` fails otherwise, and RLS is hard rule 1.
- **Never edit an existing migration; make the downgrade work.** Why: applied migrations are immutable in every environment.
- **A test that downgrades from head uses the `private_stack` fixture (its own database), never `stack_settings`/`owner_engine`; round trips from a parent revision use their own `CREATE DATABASE` like `empty_db`.** Why: a downgrade on the shared database empties every later table for the tests after it on the same xdist worker (PR #704, #719).
