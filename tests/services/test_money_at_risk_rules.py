"""Money at risk rules, hermetic (#661, ADR 0701): mapping feed alerts to items, the order, the
sentences and action labels, the resolution table, the feed severities, and the Celery wiring."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.core.alert_constants import AlertKind
from app.core.constants import ActorType
from app.core.copy.money_at_risk import (
    MONEY_AT_RISK_ACTION_LABELS,
    MONEY_AT_RISK_EXPLANATIONS,
    MONEY_AT_RISK_KIND_LABELS,
)
from app.core.money_at_risk_constants import (
    MONEY_AT_RISK_SNAPSHOT_TASK,
    MONEY_AT_RISK_TENANT_TASK,
    MoneyAtRiskKind,
    MoneyAtRiskResolution,
    SuggestedActionCode,
)
from app.core.money_constants import AlertSeverity
from app.core.tenancy import NoTenantContextError, TenantContext
from app.repositories.money_at_risk import SubjectState
from app.services.alerts.registry import RawAlert
from app.services.alerts.sources.money_at_risk import scrip_severity, unclaimed_severity
from app.services.money_at_risk.service import (
    MONEY_KIND_OF,
    RULES,
    SnapshotReport,
    explanation,
    order_key,
    resolution_for,
    risk_item,
)
from app.workers import money_at_risk_tasks
from app.workers.base import TENANT_KWARG
from app.workers.celery_app import celery_app

TODAY = date(2026, 12, 9)
R = MoneyAtRiskResolution


def raw(
    kind: AlertKind,
    amount: str | None = "100",
    currency: str = "USD",
    *,
    due: int | None = 10,
    subject_type: str = "invoice",
    params: dict[str, str] | None = None,
) -> RawAlert:
    return RawAlert(
        kind=kind,
        severity=AlertSeverity.WARNING,
        subject_type=subject_type,
        subject_id=uuid.uuid4(),
        subject_ref="REF-1",
        href="/x",
        due_on=TODAY + timedelta(days=due) if due is not None else None,
        params=params or {},
        amount=(currency, Decimal(amount)) if amount is not None else None,
    )


def test_items_from_feed_alerts() -> None:
    near = risk_item(raw(AlertKind.PROCEEDS_DEADLINE_NEAR, due=5), TODAY)
    passed = risk_item(raw(AlertKind.PROCEEDS_DEADLINE_PASSED, due=-9), TODAY)
    assert near is not None
    assert passed is not None
    # One money kind (and key prefix) for near and passed, so the snapshot row survives the move.
    assert near.kind is passed.kind is MoneyAtRiskKind.PROCEEDS_DEADLINE
    assert near.key.startswith("proceeds_deadline:invoice:")
    assert (near.action, passed.action) == (
        SuggestedActionCode.CHASE_BUYER,
        SuggestedActionCode.REQUEST_EXTENSION,
    )
    # Zero amounts, alerts without an amount and kinds that are not money are never items.
    assert risk_item(raw(AlertKind.EBRC_MISSING, "0"), TODAY) is None
    assert risk_item(raw(AlertKind.EBRC_MISSING, None), TODAY) is None
    assert risk_item(raw(AlertKind.LOT_EXPIRING_UNALLOCATED), TODAY) is None
    blocked = risk_item(raw(AlertKind.INCENTIVE_UNCLAIMED, params={"status": "blocked"}), TODAY)
    eligible = risk_item(raw(AlertKind.INCENTIVE_UNCLAIMED, params={"status": "eligible"}), TODAY)
    assert blocked is not None
    assert eligible is not None
    assert blocked.action is SuggestedActionCode.CLEAR_BLOCKER
    assert eligible.action is SuggestedActionCode.FILE_CLAIM
    # Every money kind has a rule and a feed kind that maps back to it.
    assert set(RULES) == set(MoneyAtRiskKind)
    assert set(MONEY_KIND_OF.values()) == set(MoneyAtRiskKind)


def test_ordering_and_explanations() -> None:
    a = risk_item(raw(AlertKind.EBRC_MISSING, "10", due=3), TODAY)
    b = risk_item(raw(AlertKind.EBRC_MISSING, "10", due=1), TODAY)
    c = risk_item(raw(AlertKind.EBRC_MISSING, "500", "EUR", due=1), TODAY)
    d = risk_item(raw(AlertKind.EBRC_MISSING, "900", "EUR", due=None), TODAY)
    e = risk_item(raw(AlertKind.EBRC_MISSING, "5000", "INR", due=2), TODAY)
    assert a
    assert b
    assert c
    assert d
    assert e
    bases: dict[str, Decimal | None] = {
        a.key: Decimal(840),
        b.key: Decimal(840),
        c.key: None,
        d.key: None,
        e.key: Decimal(5000),
    }
    ordered = sorted([a, b, c, d, e], key=lambda i: order_key(i, bases[i.key]))
    # Base amount desc; same base: earlier due first; no base after, by original amount desc.
    assert [i.key for i in ordered] == [e.key, b.key, a.key, d.key, c.key]

    # Every kind has a sentence and every action a label; none says "agent".
    assert set(MONEY_AT_RISK_KIND_LABELS) == {k.value for k in MoneyAtRiskKind}
    assert set(MONEY_AT_RISK_ACTION_LABELS) == {c.value for c in SuggestedActionCode}
    assert {k.value for k in MoneyAtRiskKind} <= set(MONEY_AT_RISK_EXPLANATIONS)
    texts = [
        *MONEY_AT_RISK_KIND_LABELS.values(),
        *MONEY_AT_RISK_ACTION_LABELS.values(),
        *MONEY_AT_RISK_EXPLANATIONS.values(),
    ]
    assert all(texts)
    assert not any("agent" in t.lower() for t in texts)

    for feed_kind in MONEY_KIND_OF:
        item = risk_item(raw(feed_kind, "40000", params={"customer": "Acme GmbH"}), TODAY)
        assert item is not None
        sentence = explanation(item, TODAY)
        assert "USD 40,000.00" in sentence
        assert "{" not in sentence
    passed = risk_item(
        raw(AlertKind.PROCEEDS_DEADLINE_PASSED, "40000", due=-9, params={"customer": "Acme GmbH"}),
        TODAY,
    )
    assert passed is not None
    assert explanation(passed, TODAY) == (
        "USD 40,000.00 from Acme GmbH was due to be realised by 30 Nov 2026; ask your bank to "
        "extend the period before it is reported."
    )
    undated = risk_item(raw(AlertKind.INCENTIVE_NOT_CREDITED, due=None), TODAY)
    assert undated is not None
    assert "no date set" in explanation(undated, TODAY)


@pytest.mark.parametrize(
    ("subject_type", "state", "expected"),
    [
        ("incentive_claim", SubjectState(status="received", received_in_full=True), R.RECOVERED),
        ("incentive_claim", SubjectState(status="received"), R.CLEARED),
        ("incentive_claim", SubjectState(status="claimed"), R.CLEARED),
        ("incentive_claim", SubjectState(status="rejected"), R.LOST),
        ("incentive_claim", SubjectState(status="expired"), R.LOST),
        ("scrip", SubjectState(status="used"), R.RECOVERED),
        ("scrip", SubjectState(status="transferred"), R.RECOVERED),
        ("scrip", SubjectState(status="expired"), R.LOST),
        ("scrip", SubjectState(status="active", archived=True), R.CLEARED),
        ("invoice", SubjectState(status="paid"), R.RECOVERED),
        ("invoice", SubjectState(status="cancelled"), R.CLEARED),
        ("realisation", SubjectState(status="complete"), R.RECOVERED),
        ("realisation", SubjectState(status="open", certificate_linked=True), R.RECOVERED),
        ("realisation", SubjectState(status="cancelled"), R.CLEARED),
        ("fx_contract", SubjectState(status="utilised"), R.RECOVERED),
        ("fx_contract", SubjectState(status="expired"), R.LOST),
        ("fx_contract", SubjectState(status="cancelled"), R.LOST),
        ("fx_contract", SubjectState(status="rolled_over"), R.CLEARED),
        ("letter_of_credit", SubjectState(status="utilized", lodged=True), R.RECOVERED),
        ("letter_of_credit", SubjectState(status="expired", lodged=True), R.RECOVERED),
        ("letter_of_credit", SubjectState(status="expired"), R.LOST),
        ("letter_of_credit", SubjectState(status="closed"), R.LOST),
        ("letter_of_credit", SubjectState(status="accepted"), R.CLEARED),
        ("invoice", None, R.CLEARED),
    ],
)
def test_resolution_table(
    subject_type: str, state: SubjectState | None, expected: MoneyAtRiskResolution
) -> None:
    kind = MoneyAtRiskKind.INCENTIVE_NOT_CREDITED  # the rule reads the record, not the kind
    assert resolution_for(kind, subject_type, state) is expected


def test_feed_severities() -> None:
    assert unclaimed_severity(None, TODAY) is AlertSeverity.INFO
    assert unclaimed_severity(TODAY + timedelta(days=31), TODAY) is AlertSeverity.INFO
    assert unclaimed_severity(TODAY + timedelta(days=30), TODAY) is AlertSeverity.WARNING
    assert unclaimed_severity(TODAY, TODAY) is AlertSeverity.WARNING
    assert unclaimed_severity(TODAY - timedelta(days=1), TODAY) is AlertSeverity.CRITICAL
    assert scrip_severity(TODAY + timedelta(days=16), TODAY) is AlertSeverity.WARNING
    assert scrip_severity(TODAY + timedelta(days=15), TODAY) is AlertSeverity.CRITICAL


class FakeSnapshot:
    seen: list[Any] = []  # noqa: RUF012 - test recorder

    def __init__(self, sessions: object) -> None:
        pass

    async def fan_out(self, queue: object) -> int:
        return 3

    async def snapshot_tenant(self, ctx: TenantContext, *, now: object) -> SnapshotReport:
        FakeSnapshot.seen.append(ctx.tenant_id)
        return SnapshotReport(items=7, recovered=1, lost=0, cleared=0, changed=7)


def test_beat_and_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSnapshot.seen = []
    monkeypatch.setattr(money_at_risk_tasks, "MoneyAtRiskSnapshot", FakeSnapshot)
    monkeypatch.setattr(money_at_risk_tasks, "get_task_queue", FakeTaskQueue)
    entry = celery_app.conf.beat_schedule["money-at-risk-snapshot"]
    assert entry["task"] == MONEY_AT_RISK_SNAPSHOT_TASK
    assert (entry["schedule"].minute, entry["schedule"].hour) == ({41}, {2})
    assert {MONEY_AT_RISK_SNAPSHOT_TASK, MONEY_AT_RISK_TENANT_TASK} <= set(celery_app.tasks)
    assert money_at_risk_tasks.snapshot_scan() == 3
    with pytest.raises(NoTenantContextError):
        money_at_risk_tasks.snapshot_tenant()
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    assert money_at_risk_tasks.snapshot_tenant(**{TENANT_KWARG: ctx.model_dump(mode="json")}) == 7
    assert FakeSnapshot.seen == [ctx.tenant_id]
