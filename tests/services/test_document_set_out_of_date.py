"""Document sets: `out_of_date` only for what a reissue acts on (#1045), hermetic. One predicate,
`reissuable`, decides both the item flag (via `staleness_flags`) and `reissue_document_set`.
The mixed set against a real database is in tests/integration/compose/test_reissue_documents.py."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest

from app.core.compose_constants import GeneratedStatus, reissuable
from app.repositories.document_set import staleness_flags
from app.repositories.messaging import out_of_date_documents


@pytest.mark.parametrize(
    ("out_of_date", "status", "is_current", "expected"),
    [
        (True, GeneratedStatus.ISSUED, True, True),
        (False, GeneratedStatus.ISSUED, True, False),
        # Drafts are never out of date.
        (True, GeneratedStatus.PROPOSED, True, False),
        (True, GeneratedStatus.BLOCKED, True, False),
        (True, GeneratedStatus.REJECTED, True, False),
        # Superseded versions are never out of date.
        (True, GeneratedStatus.SUPERSEDED, True, False),
        (True, GeneratedStatus.ISSUED, False, False),
    ],
)
def test_reissuable(
    out_of_date: bool, status: GeneratedStatus, is_current: bool, expected: bool
) -> None:
    assert reissuable(out_of_date=out_of_date, status=status.value, is_current=is_current) is (
        expected
    )


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.calls = 0

    async def execute(self, _stmt: Any) -> _Result:
        self.calls += 1
        return _Result(self.rows)


async def test_staleness_flags_use_the_reissue_predicate() -> None:
    draft, superseded, changed, unchanged = (uuid.uuid4() for _ in range(4))
    session = _Session(
        [
            (draft, True, ["master.consignee_lines.0"], "proposed", True),
            (superseded, True, ["master.consignee_lines.0"], "issued", False),
            (changed, True, ["master.consignee_lines.0"], "issued", True),
            (unchanged, False, [], "issued", True),
        ]
    )
    flags = await staleness_flags(cast(Any, session), [draft, superseded, changed, unchanged])
    assert {d: f[0] for d, f in flags.items()} == {
        draft: False,
        superseded: False,
        changed: True,
        unchanged: False,
    }
    # Changed fields only alongside the flag.
    assert {d: f[1] for d, f in flags.items()} == {
        draft: [],
        superseded: [],
        changed: ["master.consignee_lines.0"],
        unchanged: [],
    }
    assert session.calls == 1


async def test_staleness_flags_without_documents_runs_no_query() -> None:
    session = _Session([])
    assert await staleness_flags(cast(Any, session), []) == {}
    assert session.calls == 0


class _Sequenced:
    """Answers each statement with the next batch of rows."""

    def __init__(self, *batches: list[tuple[Any, ...]]) -> None:
        self.batches = list(batches)

    async def execute(self, _stmt: Any) -> _Result:
        return _Result(self.batches.pop(0))


async def test_send_time_warning_uses_the_reissue_predicate() -> None:
    changed, superseded, draft, merged = (uuid.uuid4() for _ in range(4))
    session = _Sequenced(
        # The attachments themselves.
        [
            (changed, True, "issued", True),
            (superseded, True, "issued", False),
            (draft, True, "proposed", True),
        ],
        # The merged set file's items: only a superseded one is flagged.
        [(merged, superseded, True, "issued", False)],
    )
    found = await out_of_date_documents(cast(Any, session), [changed, superseded, draft, merged])
    assert found == {changed}
