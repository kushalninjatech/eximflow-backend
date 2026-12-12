"""Export proceeds deadlines (finance records): passed is critical, within 30 days is a warning.

The rule is the dashboard's (`proceeds_at_risk`, moved to a module function so both read one)."""

from __future__ import annotations

from app.core.alert_constants import MAX_PER_SOURCE, PROCEEDS_NEAR_DAYS, AlertKind
from app.core.money_constants import AlertSeverity, ProceedsSource
from app.core.permissions import Permission
from app.db.session import DbSession
from app.repositories.dashboard import DashboardRepository
from app.services.alerts.registry import AlertContext, RawAlert, register
from app.services.proceeds_deadlines import proceeds_at_risk


def _date(value: object) -> str:
    return value.strftime("%d %b %Y") if hasattr(value, "strftime") else str(value)


class ProceedsAlertSource:
    kinds: tuple[AlertKind, ...] = (
        AlertKind.PROCEEDS_DEADLINE_PASSED,
        AlertKind.PROCEEDS_DEADLINE_NEAR,
    )
    read_permission = Permission.FINANCE_READ
    write_permission = Permission.FINANCE_WRITE

    async def collect(self, db: DbSession, actx: AlertContext) -> list[RawAlert]:
        items, _applies = await proceeds_at_risk(
            DashboardRepository(db),
            actx.tenant,
            actx.today,
            # The feed hides the amount from members who can't see money; the text does here.
            visible=True,
            window_days=PROCEEDS_NEAR_DAYS,
        )
        out: list[RawAlert] = []
        # `items` are most urgent first (earliest deadline).
        for item in items[:MAX_PER_SOURCE]:
            passed = item.days_left < 0
            is_invoice = item.source is ProceedsSource.INVOICE
            subject_type = "invoice" if is_invoice else "realisation"
            subject_id = item.invoice_id if is_invoice else item.realisation_id
            if subject_id is None:
                continue
            shown = actx.amounts_visible and item.amount is not None
            amount = (
                f"{item.currency} {item.amount:,.2f}"
                if shown and item.amount is not None
                else f"an amount in {item.currency}"
            )
            out.append(
                RawAlert(
                    kind=(
                        AlertKind.PROCEEDS_DEADLINE_PASSED
                        if passed
                        else AlertKind.PROCEEDS_DEADLINE_NEAR
                    ),
                    severity=AlertSeverity.CRITICAL if passed else AlertSeverity.WARNING,
                    subject_type=subject_type,
                    subject_id=subject_id,
                    subject_ref=item.invoice_ref,
                    href=item.href,
                    due_on=item.deadline,
                    params={
                        "ref": item.invoice_ref or "an export invoice",
                        "date": _date(item.deadline),
                        "customer": item.customer_name or "Customer",
                        "amount": amount,
                    },
                    # The currency is always shown; the amount only when the member sees money.
                    amount=(item.currency, item.amount) if item.amount is not None else None,
                )
            )
        return out


register(ProceedsAlertSource())
