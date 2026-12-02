"""Hermetic checks of the sell-extras building blocks (ADRs 0136-0138): request validation, the
AI-value normalisers, the confirmation gate, the feedback reminder time and every deviation's
display line."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.exceptions import ConflictError
from app.core.sell_constants import DeviationSeverity
from app.rules.lc.terms_sheet import Deviation
from app.schemas.buyer_po import BuyerPoCreate, BuyerPoUpdate, DifferenceDecisionIn
from app.schemas.lc_terms_sheet import LcTermsSheetUpdate
from app.schemas.sales import IncentiveRateIn
from app.schemas.sample import SampleCreate, SampleFeedbackIn, SampleTransition
from app.services import buyer_po_service as bpo
from app.services.confirm_guards import OrderToConfirm
from app.services.lc_terms_check import country_name, deviation_read
from app.services.sample_service import feedback_due, feedback_key

# ---------------------------------------------------------------- request validation


def _order() -> OrderToConfirm:
    return OrderToConfirm(
        sales_order_id=uuid.uuid4(), ref="SO-1", customer_id=uuid.uuid4(), entity_id=uuid.uuid4()
    )


def test_incentive_rates_by_source() -> None:
    assert IncentiveRateIn.model_validate({"code": "rodtep", "rate_pct": "1.2"}).code == "RODTEP"
    pack = IncentiveRateIn.model_validate({"code": "RODTEP", "source": "pack"})
    assert (pack.rate_pct, pack.confirm_unverified) == (None, False)
    with pytest.raises(ValidationError, match="country pack"):
        IncentiveRateIn.model_validate({"code": "RODTEP"})
    with pytest.raises(ValidationError, match="don't type a rate"):
        IncentiveRateIn.model_validate({"code": "RODTEP", "source": "pack", "rate_pct": "1"})


def test_sample_requests() -> None:
    base = {
        "customer_id": str(uuid.uuid4()),
        "lines": [{"description": "x", "quantity": "1", "unit": "kgm"}],
    }
    assert SampleCreate.model_validate(base).lines[0].unit == "KGM"
    for bad in (
        {**base, "lines": []},
        {**base, "goods_cost": 1.5},
        {**base, "goods_cost": "-1"},
        {**base, "send_to": "x"},
    ):
        with pytest.raises(ValidationError):
            SampleCreate.model_validate(bad)
    with pytest.raises(ValidationError, match="rejected"):
        SampleFeedbackIn.model_validate({"outcome": "rejected"})
    assert SampleFeedbackIn.model_validate({"outcome": "approved"}).notes is None
    with pytest.raises(ValidationError):
        SampleTransition.model_validate({"to": "dispatched"})


def test_buyer_po_requests() -> None:
    line = {"description": "Acetone", "quantity": "1000", "unit": "KGM", "unit_price": "1.25"}
    po = BuyerPoCreate.model_validate({"lines": [line], "incoterm": "CIF"})
    assert (po.documents_required, po.document_id) == ([], None)
    with pytest.raises(ValidationError):
        BuyerPoCreate.model_validate({"lines": [{**line, "quantity": "0"}]})
    with pytest.raises(ValidationError):
        BuyerPoCreate.model_validate({"lines": [line], "incoterm": "XYZ"})
    assert BuyerPoUpdate.model_validate({}).model_fields_set == set()
    with pytest.raises(ValidationError, match="must change"):
        DifferenceDecisionIn.model_validate(
            {"difference_id": str(uuid.uuid4()), "decision": "rejected"}
        )
    with pytest.raises(ValidationError):
        DifferenceDecisionIn.model_validate(
            {"difference_id": str(uuid.uuid4()), "decision": "pending"}
        )
    with pytest.raises(ValidationError):
        LcTermsSheetUpdate.model_validate({"terms": {"amount": "1"}})


# ---------------------------------------------------------------- AI value normalisers


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2026-12-01", date(2026, 12, 1)), ("01/12/2026", None), ("2026-02-30", None), ("", None)],
)
def test_dates_are_iso_only(value: str, expected: date | None) -> None:
    assert bpo._date(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1650.00", Decimal("1650.00")),
        (" 16000 ", Decimal("16000")),
        ("16,000", None),
        ("1.23456", None),
        ("-1", None),
        ("1e3", None),
    ],
)
def test_numbers_are_plain_decimals(value: str, expected: Decimal | None) -> None:
    assert bpo._number(value) == expected


def test_codes_and_flags() -> None:
    assert bpo._currency("usd") == "USD"
    assert bpo._currency("XXX") is None
    assert bpo._incoterm(" cif ") == "CIF"
    assert bpo._incoterm("FREE") is None
    assert bpo._allowed("Allowed") is True
    assert bpo._allowed("not-allowed") is False
    assert bpo._allowed("PROHIBITED") is False
    assert bpo._allowed("maybe") is None


# ---------------------------------------------------------------- the confirmation gate


@dataclass
class _Po:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    reviewed_at: datetime | None = datetime(2026, 12, 1, tzinfo=UTC)


@dataclass
class _Diff:
    severity: str
    decision: str = "pending"
    status: str = "open"


class _Pos:
    def __init__(self, po: _Po | None) -> None:
        self.po = po

    async def current(self, sales_order_id: uuid.UUID) -> _Po | None:
        return self.po


class _Diffs:
    def __init__(self, rows: list[_Diff]) -> None:
        self.rows = rows

    async def for_pos(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[_Diff]]:
        return {ids[0]: self.rows}


def gate(po: _Po | None, rows: list[_Diff]) -> bpo.BuyerPoGate:
    return bpo.BuyerPoGate(_Pos(po), _Diffs(rows))  # type: ignore[arg-type]


async def test_no_po_or_only_information_never_blocks() -> None:
    await gate(None, []).ensure_can_confirm(_order())
    await gate(_Po(), [_Diff("info")]).ensure_can_confirm(_order())
    await gate(_Po(), [_Diff("blocking", status="resolved")]).ensure_can_confirm(_order())
    await gate(
        _Po(), [_Diff("blocking", "accepted"), _Diff("warning", "accepted")]
    ).ensure_can_confirm(_order())


@pytest.mark.parametrize(
    ("po", "rows", "code"),
    [
        (_Po(reviewed_at=None), [], "buyer_po_not_reviewed"),
        (_Po(), [_Diff("warning")], "buyer_po_differences_open"),
        (_Po(), [_Diff("blocking", "rejected")], "buyer_po_differences_open"),
    ],
)
async def test_undecided_rejected_or_unreviewed_blocks(
    po: _Po, rows: list[_Diff], code: str
) -> None:
    with pytest.raises(ConflictError) as exc:
        await gate(po, rows).ensure_can_confirm(_order())
    assert exc.value.details["code"] == code


def test_summary_counts() -> None:
    rows = [
        _Diff("blocking", "accepted"),
        _Diff("warning", "rejected"),
        _Diff("warning"),
        _Diff("info"),
        _Diff("blocking", status="resolved"),
    ]
    s = bpo.summarise(_Po(), rows)  # type: ignore[arg-type]
    assert (s.blocking, s.warning, s.info) == (1, 2, 1)
    assert (s.pending, s.accepted, s.rejected, s.can_confirm) == (1, 1, 1, False)
    assert len(s.reasons) == 1


# ---------------------------------------------------------------- reminders and messages


def test_the_feedback_reminder_is_nine_in_the_workspace_zone() -> None:
    day = date(2026, 12, 16)
    assert feedback_due(day, "Asia/Kolkata") == datetime(2026, 12, 16, 3, 30, tzinfo=UTC)
    assert feedback_due(day, None) == datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    assert feedback_due(day, "Not/AZone") == datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    sid = uuid.uuid4()
    assert feedback_key(sid, day) == f"sample.feedback_due:{sid}:2026-12-16"


@pytest.mark.parametrize("field_name", sorted(copy.LC_TERMS_DEVIATIONS))
def test_every_deviation_has_a_display_line(field_name: str) -> None:
    read = deviation_read(Deviation("48", field_name, DeviationSeverity.WARNING, "21", "14"))
    assert read.message
    assert "{" not in read.message
    assert "agent" not in read.message.lower()


def test_country_names() -> None:
    assert country_name("IN") == "India"
    assert country_name(None) == ""
    assert country_name("QQ") == "QQ"


def test_sell_copy_never_says_agent() -> None:
    texts = [
        *copy.BUYER_PO.values(),
        *copy.BUYER_PO_DIFFERENCES.values(),
        *copy.BUYER_PO_DECISION_LABELS.values(),
        *copy.SAMPLES.values(),
        *copy.SAMPLE_STATUS_LABELS.values(),
        *copy.LC_TERMS.values(),
        *copy.LC_TERMS_DEVIATIONS.values(),
        *copy.INCENTIVE_RATE_STATUS.values(),
    ]
    assert not [t for t in texts if "agent" in t.lower()]
