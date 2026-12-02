"""The bridge's only local storage: which job items it sent to Tally and what Tally said.

Write-ahead: an item is marked `sending` before its XML goes to Tally and `done` with the outcome
afterwards. When EximFlow leases the same item again (its earlier report was lost, or the lease ran
out):

- `done` with a success (created/altered/cancelled/exported) → the stored outcome is reported again
  and Tally is not called, so nothing is recorded twice;
- `sending` → the bridge stopped between sending and hearing back: reported `in_doubt` (and stored
  as such), never re-sent by itself — a person checks Tally first;
- `done` with `in_doubt` → reported `in_doubt` again, unless EximFlow sends the item with a higher
  `generation` (a person checked Tally and pressed Retry): then it is sent again;
- `done` with rejected/unreachable → sent again (Tally recorded nothing).

Stored per item: ids, operation, outcome, Tally's id, counters and at most the first error line
(300 characters; Tally's error text may name a ledger). No amounts, addresses or narrations.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

SUCCESS: Final = frozenset({"created", "altered", "cancelled", "exported"})
MAX_MESSAGE: Final = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_items (
    item_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    op TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK (state IN ('sending', 'done')),
    outcome TEXT,
    tally_id TEXT,
    counters_json TEXT,
    message TEXT,
    updated_at TEXT NOT NULL
)
"""


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class LogEntry:
    item_id: str
    job_id: str
    op: str
    state: str
    outcome: str | None
    tally_id: str | None
    generation: int = 0
    counters: dict[str, int] = field(default_factory=dict)
    message: str | None = None
    updated_at: datetime | None = None

    @property
    def succeeded(self) -> bool:
        return self.state == "done" and self.outcome in SUCCESS


class JobLog:
    def __init__(self, path: Path, *, clock: Callable[[], datetime] = _utcnow) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._clock = clock
        self._db = sqlite3.connect(str(path), isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")  # the write-ahead mark must reach the disk
        self._db.execute(_SCHEMA)

    @property
    def path(self) -> Path:
        return self._path

    def begin(self, item_id: str, job_id: str, op: str, *, generation: int = 0) -> None:
        """Mark the item as being sent (replaces an earlier non-success outcome)."""
        self._db.execute(
            "INSERT INTO job_items (item_id, job_id, op, generation, state, updated_at)"
            " VALUES (?, ?, ?, ?, 'sending', ?)"
            " ON CONFLICT(item_id) DO UPDATE SET job_id = excluded.job_id, op = excluded.op,"
            " generation = excluded.generation, state = 'sending', outcome = NULL,"
            " tally_id = NULL, counters_json = NULL, message = NULL,"
            " updated_at = excluded.updated_at",
            (item_id, job_id, op, generation, self._now()),
        )

    def finish(
        self,
        item_id: str,
        *,
        job_id: str,
        op: str,
        outcome: str,
        generation: int = 0,
        tally_id: str | None = None,
        counters: dict[str, int] | None = None,
        message: str | None = None,
    ) -> None:
        self._db.execute(
            "INSERT INTO job_items (item_id, job_id, op, generation, state, outcome, tally_id,"
            " counters_json, message, updated_at) VALUES (?, ?, ?, ?, 'done', ?, ?, ?, ?, ?)"
            " ON CONFLICT(item_id) DO UPDATE SET job_id = excluded.job_id, op = excluded.op,"
            " generation = excluded.generation, state = 'done', outcome = excluded.outcome,"
            " tally_id = excluded.tally_id,"
            " counters_json = excluded.counters_json, message = excluded.message,"
            " updated_at = excluded.updated_at",
            (
                item_id,
                job_id,
                op,
                generation,
                outcome,
                tally_id,
                json.dumps(counters, sort_keys=True) if counters else None,
                message[:MAX_MESSAGE] if message else None,
                self._now(),
            ),
        )

    def lookup(self, item_id: str) -> LogEntry | None:
        row = self._db.execute(
            "SELECT item_id, job_id, op, state, outcome, tally_id, counters_json, message,"
            " updated_at, generation FROM job_items WHERE item_id = ?",
            (item_id,),
        ).fetchone()
        if row is None:
            return None
        counters = json.loads(row[6]) if row[6] else {}
        return LogEntry(
            item_id=row[0],
            job_id=row[1],
            op=row[2],
            state=row[3],
            outcome=row[4],
            tally_id=row[5],
            generation=int(row[9]),
            counters={str(k): int(v) for k, v in counters.items()},
            message=row[7],
            updated_at=datetime.fromisoformat(row[8]),
        )

    def prune(self, older_than: datetime) -> int:
        """Forget finished items last touched before `older_than`. Items still `sending` stay:
        they are the evidence that something may be in Tally unreported."""
        cursor = self._db.execute(
            "DELETE FROM job_items WHERE state = 'done' AND updated_at < ?",
            (older_than.astimezone(UTC).isoformat(),),
        )
        return cursor.rowcount

    def count(self) -> int:
        row = self._db.execute("SELECT count(*) FROM job_items").fetchone()
        return int(row[0])

    def close(self) -> None:
        self._db.close()

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()
