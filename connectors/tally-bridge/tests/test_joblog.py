from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from eximflow_tally_bridge.joblog import JobLog


def test_write_ahead_then_done(job_log: JobLog) -> None:
    job_log.begin("item-1", "job-1", "voucher.create")
    entry = job_log.lookup("item-1")
    assert entry is not None
    assert (entry.state, entry.outcome, entry.succeeded) == ("sending", None, False)
    job_log.finish(
        "item-1",
        job_id="job-1",
        op="voucher.create",
        outcome="created",
        tally_id="1001",
        counters={"created": 1, "errors": 0},
    )
    entry = job_log.lookup("item-1")
    assert entry is not None
    assert (entry.state, entry.outcome, entry.tally_id) == ("done", "created", "1001")
    assert entry.counters == {"created": 1, "errors": 0}
    assert entry.succeeded
    assert job_log.lookup("missing") is None


def test_begin_replaces_an_earlier_failure(job_log: JobLog) -> None:
    job_log.finish(
        "item-1", job_id="job-1", op="voucher.create", outcome="rejected", message="x" * 500
    )
    entry = job_log.lookup("item-1")
    assert entry is not None
    assert entry.message is not None
    assert len(entry.message) == 300
    job_log.begin("item-1", "job-2", "voucher.create", generation=2)
    entry = job_log.lookup("item-1")
    assert entry is not None
    assert (entry.job_id, entry.state, entry.message, entry.generation) == (
        "job-2",
        "sending",
        None,
        2,
    )


def test_the_mark_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "data" / "joblog.sqlite3"
    first = JobLog(path)
    first.begin("item-1", "job-1", "voucher.create")
    first.close()  # the process died here
    second = JobLog(path)
    entry = second.lookup("item-1")
    assert entry is not None
    assert entry.state == "sending"
    second.close()


def test_prune_keeps_items_still_sending(tmp_path: Path) -> None:
    path = tmp_path / "joblog.sqlite3"
    old = datetime(2026, 10, 1, tzinfo=UTC)
    then = JobLog(path, clock=lambda: old)
    then.finish("old-done", job_id="j", op="voucher.create", outcome="created")
    then.begin("old-sending", "j", "voucher.create")
    then.close()
    now = JobLog(path, clock=lambda: old + timedelta(days=60))
    now.finish("new-done", job_id="j", op="voucher.create", outcome="created")
    assert now.prune(old + timedelta(days=30)) == 1
    assert now.lookup("old-done") is None
    assert now.lookup("old-sending") is not None
    assert now.lookup("new-done") is not None
    assert now.count() == 2
    now.close()


def test_no_customer_data_columns(job_log: JobLog) -> None:
    columns = {
        row[1] for row in sqlite3.connect(str(job_log.path)).execute("PRAGMA table_info(job_items)")
    }
    assert columns == {
        "item_id",
        "job_id",
        "op",
        "generation",
        "state",
        "outcome",
        "tally_id",
        "counters_json",
        "message",
        "updated_at",
    }
