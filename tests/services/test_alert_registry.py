"""The alerts feed registry and copy (#651, ADR 0700), hermetic: a kind has one source, every
source declares real kinds, every produced kind has its texts, every kind has a label, and the
declared kinds, the migration's CHECK and the notification kind agree."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core import copy
from app.core.alert_constants import ALERT_KEY_PATTERN, AlertKind, alert_key
from app.core.exceptions import NotFoundError
from app.core.money_constants import AlertSeverity
from app.core.permissions import Permission
from app.core.record_constants import EMAIL_BY_DEFAULT, NotificationKind
from app.services.alerts import registry
from app.services.alerts.feed import _amount_of, _order, parse_key
from app.services.alerts.registry import AlertContext, RawAlert, sources


class _Duplicate:
    kinds: tuple[AlertKind, ...] = (AlertKind.LOT_EXPIRING_UNALLOCATED,)
    read_permission = Permission.TRADE_READ
    write_permission = Permission.TRADE_WRITE

    async def collect(self, db: object, actx: AlertContext) -> list[RawAlert]:  # pragma: no cover
        return []


def test_ac7_registry_and_copy_are_complete() -> None:
    # A second source for a registered kind is refused, and leaves the registry as it was.
    before = sources()
    with pytest.raises(ValueError, match="lot_expiring_unallocated"):
        registry.register(_Duplicate())
    assert sources() == before

    produced: set[AlertKind] = set()
    for source in before:
        assert source.kinds, "a source declares at least one kind"
        for kind in source.kinds:
            assert isinstance(kind, AlertKind)
            assert registry.source_for(kind) is source
            produced.add(kind)
        assert source.read_permission in Permission
        assert source.write_permission in Permission
    # --- #668: the money and LC kinds have their source (tests/integration/alerts).
    from_668 = {
        AlertKind.EBRC_MISSING,
        AlertKind.LC_SHIPMENT_DATE_NEAR,
        AlertKind.LC_PRESENTATION_CLOSING,
        AlertKind.LC_AMENDMENT_PENDING,
        AlertKind.FORWARD_COVER_MATURING,
        AlertKind.INCENTIVE_NOT_CREDITED,
    }
    assert from_668 <= produced
    assert all(registry.source_for(k) is not None for k in from_668)
    produced = produced - from_668
    # --- end #668
    # --- #661: incentives not claimed and scrips expiring have their source
    # (tests/integration/money_at_risk).
    from_661 = {AlertKind.INCENTIVE_UNCLAIMED, AlertKind.SCRIP_EXPIRING}
    assert from_661 <= produced
    assert all(registry.source_for(k) is not None for k in from_661)
    produced = produced - from_661
    from_668 = from_668 | from_661
    # --- end #661
    # --- #885
    from_885 = {AlertKind.PROCEEDS_CAUTION_RISK}
    assert from_885 <= produced
    produced = produced - from_885
    from_668 = from_668 | from_885
    # --- end #885
    # The four kinds of #651 are built; the rest have no source yet.
    assert produced == {
        AlertKind.PROCEEDS_DEADLINE_PASSED,
        AlertKind.PROCEEDS_DEADLINE_NEAR,
        AlertKind.LOT_EXPIRING_UNALLOCATED,
        AlertKind.REGISTRATION_EXPIRING,
        # --- #669
        AlertKind.QUOTATION_BELOW_MARGIN_FLOOR,
        AlertKind.DOCUMENTS_INCOMPLETE,
        # --- end #669
    }
    # --- #661: every declared kind now has a source.
    assert all(registry.source_for(k) is not None for k in AlertKind)

    for kind in produced | from_668:
        texts = copy.ALERT_FEED[kind.value]
        assert texts["title"]
        assert "message" in texts
    assert set(copy.ALERT_FEED) <= {k.value for k in AlertKind}
    assert set(copy.ALERT_KIND_LABELS) == {k.value for k in AlertKind}
    assert all(copy.ALERT_KIND_LABELS.values())
    # No user-facing text says "agent".
    every = [
        *copy.ALERT_KIND_LABELS.values(),
        *(t for d in copy.ALERT_FEED.values() for t in d.values()),
        *copy.ALERT_FEED_ERRORS.values(),
        *copy.ALERT_ACTION_LABELS.values(),
        *copy.NOTIFICATION_TEXT["alert_assigned"].values(),
    ]
    assert not any("agent" in t.lower() for t in every)


def test_kinds_agree_with_the_migration_and_the_notification_kind() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "0700_alert_states.py"
    spec = importlib.util.spec_from_file_location("migration_0700", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # --- #885: 0886 adds proceeds_caution_risk to the CHECK.
    path_0886 = path.parent / "0886_proceeds_caution_alert.py"
    spec_0886 = importlib.util.spec_from_file_location("migration_0886", path_0886)
    assert spec_0886 is not None
    assert spec_0886.loader is not None
    m0886 = importlib.util.module_from_spec(spec_0886)
    spec_0886.loader.exec_module(m0886)
    assert set(module.KINDS) | set(m0886.ADDED_KINDS) == {k.value for k in AlertKind}
    # --- end #885
    assert NotificationKind.ALERT_ASSIGNED.value == module.NOTIFICATION_KIND
    assert NotificationKind.ALERT_ASSIGNED not in EMAIL_BY_DEFAULT
    for table in (
        copy.NOTIFICATION_TEXT,
        copy.NOTIFICATION_PUSH_TEXT,
        copy.NOTIFICATION_KIND_LABELS,
    ):
        assert "alert_assigned" in table


def test_keys_round_trip_and_bad_keys_are_not_found() -> None:
    subject = uuid.uuid4()
    key = alert_key(AlertKind.LOT_EXPIRING_UNALLOCATED, "lot", subject)
    assert parse_key(key) == (AlertKind.LOT_EXPIRING_UNALLOCATED, "lot", subject)
    import re

    assert re.match(ALERT_KEY_PATTERN, key)
    for bad in (
        f"no_such_kind:lot:{subject}",
        f"lot_expiring_unallocated:lot:{str(subject)[:-1]}",
        "lot_expiring_unallocated:lot:not-a-uuid-not-a-uuid-not-a-uuid-xx",
    ):
        with pytest.raises(NotFoundError):
            parse_key(bad)


def _raw(severity: AlertSeverity, due: date | None, subject: uuid.UUID) -> RawAlert:
    return RawAlert(
        kind=AlertKind.LOT_EXPIRING_UNALLOCATED,
        severity=severity,
        subject_type="lot",
        subject_id=subject,
        subject_ref=None,
        href="/x",
        due_on=due,
        params={},
    )


def test_amounts_are_hidden_from_members_who_cannot_see_money() -> None:
    raw = RawAlert(
        kind=AlertKind.PROCEEDS_DEADLINE_PASSED,
        severity=AlertSeverity.CRITICAL,
        subject_type="invoice",
        subject_id=uuid.uuid4(),
        subject_ref="INV-1",
        href="/x",
        due_on=date(2026, 1, 1),
        params={},
        amount=("USD", Decimal("12400.0000")),
    )
    shown = _amount_of(raw, True)
    assert shown is not None
    assert (shown.currency, shown.amount) == ("USD", Decimal("12400.0000"))
    hidden = _amount_of(raw, False)
    assert hidden is not None
    assert (hidden.currency, hidden.amount) == ("USD", None)
    assert _amount_of(_raw(AlertSeverity.INFO, None, uuid.uuid4()), True) is None


def test_feed_order_is_severity_then_due_date_nulls_last_then_key() -> None:
    from app.services.alerts.feed import _Live

    ids = [uuid.UUID(int=n) for n in range(1, 6)]
    rows = [
        _raw(AlertSeverity.WARNING, date(2026, 1, 5), ids[0]),
        _raw(AlertSeverity.CRITICAL, None, ids[1]),
        _raw(AlertSeverity.CRITICAL, date(2026, 3, 1), ids[2]),
        _raw(AlertSeverity.INFO, date(2026, 1, 1), ids[3]),
        _raw(AlertSeverity.WARNING, date(2026, 1, 5), ids[4]),
    ]
    lives = [
        _Live(r, alert_key(r.kind, r.subject_type, r.subject_id), sources()[0], None) for r in rows
    ]
    ordered = [row.raw.subject_id for row in sorted(lives, key=_order)]
    assert ordered == [ids[2], ids[1], ids[0], ids[4], ids[3]]
