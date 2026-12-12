"""voice note shadow job: `voice_note_reading` in the shadow job CHECKs

Revision ID: 0912
Revises: 0911
Create Date: 2026-12-12

Written by hand (ticket #127, the pattern of migration 0904).

Voice notes run in shadow mode (ADR 0463 item 1: #127 adds `voice_notes` to the shadow features
together with its `ShadowJob`), so the `job` CHECKs of `shadow_runs`, `shadow_matches` and
`ai_job_metrics_daily` gain `voice_note_reading`. Each CHECK is rebuilt from its live definition
(other modules may extend it too). No new table, no row-level security change.

The ticket reserved no id; this is the one the orchestrator gave (re-chained in the train).

Downgrade deletes the rows of the job (shadow bookkeeping only) and rebuilds the CHECKs without it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0912"
down_revision: str | None = "0911"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("shadow_runs", "shadow_matches", "ai_job_metrics_daily")
NEW_JOBS = ("voice_note_reading",)


def _name(table: str) -> str:
    return f"ck_{table}_job_valid"


def _jobs(table: str) -> list[str]:
    """The values the job CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": _name(table)},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_jobs(table: str, values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {_name(table)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table)} CHECK (job IN ({listed}))")


def upgrade() -> None:
    for table in TABLES:
        jobs = _jobs(table)
        _set_jobs(table, [*jobs, *(j for j in NEW_JOBS if j not in jobs)])


def downgrade() -> None:
    listed = ", ".join(f"'{j}'" for j in NEW_JOBS)
    # Matches point at runs: delete them first. FORCE RLS hides every tenant's rows even from the
    # owner, so it is lifted for each delete, inside the migration's transaction.
    for table in ("shadow_matches", "ai_job_metrics_daily", "shadow_runs"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE job IN ({listed})")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    for table in TABLES:
        _set_jobs(table, [j for j in _jobs(table) if j not in NEW_JOBS])
