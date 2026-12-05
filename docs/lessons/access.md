# Lessons: access

- **Every list/read taking `include_archived` calls `ensure_can_see_archived(permissions, include_archived)`** (`app/services/record_support.py`). Why: without it any role can read archived rows (missed in #236).
- **Tasks for a team, not a person**: assign by role/permission, not to `created_by`. Why: work must reach whoever holds the role today.
- **Test a permission denial for each role the ticket names.** Why: owner-only tests pass even when `require(...)` is missing.
- **Test tenant isolation for every new table** (tenant A can't read/write tenant B). Why: hard rule 1; RLS gaps are blockers.
