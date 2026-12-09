"""Lots expiring (or expired) with stock not allocated (trade records, ADR 0140)."""

from __future__ import annotations

from datetime import timedelta

from app.core.alert_constants import AlertKind
from app.core.buying_constants import DEFAULT_EXPIRY_ALERT_DAYS
from app.core.money_constants import AlertSeverity
from app.core.subjects import SubjectType, spec_for
from app.db.session import DbSession
from app.repositories.alerts import AlertQueries
from app.repositories.buying import PurchasingSettingsRepository
from app.services.alerts.registry import AlertContext, RawAlert, register
from app.services.buying.support import fmt

_SPEC = spec_for(SubjectType.LOT)


class LotAlertSource:
    kinds: tuple[AlertKind, ...] = (AlertKind.LOT_EXPIRING_UNALLOCATED,)
    read_permission = _SPEC.read
    write_permission = _SPEC.write

    async def collect(self, db: DbSession, actx: AlertContext) -> list[RawAlert]:
        # The workspace's alert window; never create the settings row for a read.
        settings = await PurchasingSettingsRepository(db).current()
        days = settings.expiry_alert_days if settings is not None else DEFAULT_EXPIRY_ALERT_DAYS
        rows = await AlertQueries(db).expiring_unallocated_lots(actx.today + timedelta(days=days))
        return [
            RawAlert(
                kind=AlertKind.LOT_EXPIRING_UNALLOCATED,
                severity=(
                    AlertSeverity.CRITICAL if r.expires_on < actx.today else AlertSeverity.WARNING
                ),
                subject_type=SubjectType.LOT.value,
                subject_id=r.id,
                subject_ref=r.ref,
                href=f"/stock/lots/{r.id}",
                due_on=r.expires_on,
                params={
                    "ref": r.ref,
                    "product": r.product_name,
                    "verb": "expired" if r.expires_on < actx.today else "expires",
                    "date": r.expires_on.strftime("%d %b %Y"),
                    "quantity": fmt(r.free_qty),
                    "unit": r.unit,
                },
            )
            for r in rows
        ]


register(LotAlertSource())
