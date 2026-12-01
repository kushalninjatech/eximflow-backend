"""C4 copy (customs, LC, bank): complete for every value, never says "agent"."""

from __future__ import annotations

from app.core import copy
from app.core.bank_constants import BankRoute, BankSubmissionStatus, DiscrepancyResolution
from app.core.rules_constants import LCStatus
from app.packs.registry import get_pack

TABLES = (
    copy.CUSTOMS,
    copy.CUSTOMS_ISSUES,
    copy.LC_LIFECYCLE,
    copy.LC_STATUS_LABELS,
    copy.LC_SCRUTINY_FLAGS,
    copy.BANK_ROUTE_LABELS,
    copy.BANK_STATUS_LABELS,
    copy.DISCREPANCY_RESOLUTION_LABELS,
    copy.BANK_SUBMISSIONS,
)


def test_no_agent_in_c4_copy() -> None:
    texts = [t for table in TABLES for t in table.values()]
    pack = get_pack("IN")
    for dtype in pack.declarations:
        assert dtype.schema is not None
        texts += [dtype.name, *dtype.schema.notes]
        texts += [f.label for f in (*dtype.schema.fields, *dtype.schema.line_fields)]
        texts += [e.name for e in dtype.schema.events]
    assert texts
    assert not [t for t in texts if "agent" in t.lower()]


def test_every_value_has_a_label() -> None:
    assert set(copy.LC_STATUS_LABELS) == {s.value for s in LCStatus}
    assert set(copy.BANK_STATUS_LABELS) == {s.value for s in BankSubmissionStatus}
    assert set(copy.BANK_ROUTE_LABELS) == {r.value for r in BankRoute}
    assert set(copy.DISCREPANCY_RESOLUTION_LABELS) == {r.value for r in DiscrepancyResolution}
    for code in ("illegal_transition", "use_acceptance", "reason_required", "date_required"):
        assert code in copy.BANK_SUBMISSIONS
    for code in ("illegal_transition", "reason_required", "has_drawings", "open_drawings"):
        assert code in copy.LC_LIFECYCLE
    assert copy.SUBJECT_LABELS["customs_declaration"]
    assert copy.SUBJECT_LABELS["bank_submission"]
