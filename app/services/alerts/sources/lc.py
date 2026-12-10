"""Letter-of-credit kinds of the alerts feed (#668): shipment date near, presentation window
closing, amendment pending. All three read trade records, so one source serves them."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from app.core.alert_constants import AlertKind
from app.core.money_constants import AlertSeverity
from app.core.subjects import SubjectType, spec_for
from app.db.session import DbSession
from app.repositories.alert_money_lc import AlertMoneyLcQueries
from app.services.alerts.registry import AlertContext, RawAlert, register
from app.services.alerts.sources.money import day_text, when_text
from app.services.payments_support import tenant_zone
from app.validators.dates import presentation_deadline

# A beneficiary LC is listed this many days before its latest shipment date, nothing shipped.
LC_SHIP_WINDOW_DAYS: Final = 14
LC_SHIP_CRITICAL_DAYS: Final = 3
# ... and this many days before its presentation deadline, nothing lodged.
LC_PRESENT_WINDOW_DAYS: Final = 7
LC_PRESENT_CRITICAL_DAYS: Final = 2
# A pending amendment is "late" this many days after it arrived; critical a week past that.
AMENDMENT_ACK_DAYS: Final = 3
AMENDMENT_CRITICAL_DAYS_LEFT: Final = -4

_SPEC = spec_for(SubjectType.LETTER_OF_CREDIT)
_TYPE = SubjectType.LETTER_OF_CREDIT.value


async def lc_shipment_dates(db: DbSession, actx: AlertContext) -> list[RawAlert]:
    rows = await AlertMoneyLcQueries(db).shipment_dates_near(
        actx.today + timedelta(days=LC_SHIP_WINDOW_DAYS)
    )
    out: list[RawAlert] = []
    for r in rows:
        left = (r.latest_shipment_date - actx.today).days
        out.append(
            RawAlert(
                kind=AlertKind.LC_SHIPMENT_DATE_NEAR,
                severity=(
                    AlertSeverity.CRITICAL
                    if left <= LC_SHIP_CRITICAL_DAYS
                    else AlertSeverity.WARNING
                ),
                subject_type=_TYPE,
                subject_id=r.id,
                subject_ref=r.lc_number,
                href=f"/letters-of-credit/{r.id}",
                due_on=r.latest_shipment_date,
                params={
                    "lc": r.lc_number,
                    "date": day_text(r.latest_shipment_date),
                    "when": when_text(left),
                },
            )
        )
    return out


async def lc_presentations(db: DbSession, actx: AlertContext) -> list[RawAlert]:
    rows = await AlertMoneyLcQueries(db).presentations_closing(
        actx.today + timedelta(days=LC_PRESENT_WINDOW_DAYS)
    )
    out: list[RawAlert] = []
    for r in rows:
        deadline = presentation_deadline(r.shipped_on, r.expiry_date, r.presentation_days)
        left = (deadline - actx.today).days
        out.append(
            RawAlert(
                kind=AlertKind.LC_PRESENTATION_CLOSING,
                severity=(
                    AlertSeverity.CRITICAL
                    if left <= LC_PRESENT_CRITICAL_DAYS
                    else AlertSeverity.WARNING
                ),
                subject_type=_TYPE,
                subject_id=r.id,
                subject_ref=r.lc_number,
                href=f"/letters-of-credit/{r.id}/presentations",
                due_on=deadline,
                params={
                    "lc": r.lc_number,
                    "date": day_text(deadline),
                    "shipped": day_text(r.shipped_on),
                    "period": str(r.presentation_days),
                    "when": when_text(left),
                },
                amount=(r.currency, r.amount),
            )
        )
    return out


async def lc_amendments(db: DbSession, actx: AlertContext) -> list[RawAlert]:
    rows = await AlertMoneyLcQueries(db).amendments_pending()
    zone = tenant_zone(actx.tenant)
    out: list[RawAlert] = []
    for r in rows:
        arrived = r.created_at.astimezone(zone).date()
        due = arrived + timedelta(days=AMENDMENT_ACK_DAYS)
        left = (due - actx.today).days
        out.append(
            RawAlert(
                kind=AlertKind.LC_AMENDMENT_PENDING,
                severity=(
                    AlertSeverity.CRITICAL
                    if left < AMENDMENT_CRITICAL_DAYS_LEFT
                    else AlertSeverity.WARNING
                ),
                subject_type="lc_amendment",
                subject_id=r.id,
                subject_ref=f"{r.lc_number} #{r.amendment_no}",
                href=f"/letters-of-credit/{r.lc_id}/amendments",
                due_on=due,
                params={
                    "lc": r.lc_number,
                    "number": str(r.amendment_no),
                    "arrived": day_text(arrived),
                },
            )
        )
    return out


class LcAlertSource:
    kinds: tuple[AlertKind, ...] = (
        AlertKind.LC_SHIPMENT_DATE_NEAR,
        AlertKind.LC_PRESENTATION_CLOSING,
        AlertKind.LC_AMENDMENT_PENDING,
    )
    read_permission = _SPEC.read
    write_permission = _SPEC.write

    async def collect(self, db: DbSession, actx: AlertContext) -> list[RawAlert]:
        return [
            *await lc_shipment_dates(db, actx),
            *await lc_presentations(db, actx),
            *await lc_amendments(db, actx),
        ]


register(LcAlertSource())
