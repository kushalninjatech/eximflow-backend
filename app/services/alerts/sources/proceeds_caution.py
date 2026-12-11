"""Unrealised export proceeds near the regulator's limit (#885): one `proceeds_caution_risk` alert
per open shipping bill with money outstanding, by `export_proceeds_rules.caution_risk` over the
rows of the export proceeds countdown (#865). A warning within 30 days of the pack's limit,
critical once it has passed or the bill is in the `caution` band. Read-only.

A pack with neither limit (most packs today) or no realisation scheme raises nothing and runs no
query. Entity scope applies through the session, as for every source."""

from __future__ import annotations

from decimal import Decimal

from app.core.alert_constants import MAX_PER_SOURCE, AlertKind
from app.core.constants import ActorType, TradeDirection
from app.core.copy.proceeds_caution import PROCEEDS_CAUTION_TEXT
from app.core.export_proceeds_constants import CautionRiskReason
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.repositories.export_proceeds import ExportProceedsRepository
from app.repositories.identity import TenantRepository
from app.schemas.export_proceeds import ExportProceedsRow
from app.services.alerts.registry import AlertContext, RawAlert, register
from app.services.alerts.sources.money import day_text
from app.services.export_proceeds_rules import CautionRisk, caution_risk
from app.services.export_proceeds_service import ExportProceedsService
from app.services.payments_support import pack_for

SUBJECT_TYPE = "customs_declaration"
_ZERO = Decimal(0)


def countdown_href(declaration_id: object) -> str:
    return f"/payments/realisation/countdown?declaration_id={declaration_id}"


def _owed(row: ExportProceedsRow) -> list[tuple[str, Decimal]]:
    return [(a.currency, a.outstanding) for a in row.amounts if a.outstanding > _ZERO]


def _amount_text(actx: AlertContext, owed: list[tuple[str, Decimal]]) -> str:
    parts = [
        f"{currency} {amount:,.2f}"
        if actx.amounts_visible
        else PROCEEDS_CAUTION_TEXT["hidden_amount"].format(currency=currency)
        for currency, amount in owed
    ]
    return PROCEEDS_CAUTION_TEXT["and"].join(parts)


class ProceedsCautionSource:
    kinds: tuple[AlertKind, ...] = (AlertKind.PROCEEDS_CAUTION_RISK,)
    read_permission = Permission.FINANCE_READ
    write_permission = Permission.FINANCE_WRITE

    async def collect(self, db: DbSession, actx: AlertContext) -> list[RawAlert]:
        if actx.tenant is None:
            return []
        scheme = pack_for(actx.tenant).realisation_for(TradeDirection.EXPORT)
        caution = scheme.caution if scheme is not None else None
        if caution is None or (
            caution.after_days_overdue is None and caution.restriction_after_months is None
        ):
            return []
        service = ExportProceedsService(
            TenantContext(tenant_id=actx.tenant.id, actor_type=ActorType.SYSTEM),
            ExportProceedsRepository(db),
            TenantRepository(db),
        )
        found: list[tuple[CautionRisk, ExportProceedsRow, list[tuple[str, Decimal]]]] = []
        for row in await service.all_open_rows():
            owed = _owed(row)
            risk = caution_risk(
                due_date=row.due_date,
                days_left=row.days_left,
                band=row.band,
                caution=caution,
                today=actx.today,
                open_=row.open,
                owed=bool(owed),
            )
            if risk is not None:
                found.append((risk, row, owed))
        # Most urgent first: the earliest limit date.
        found.sort(
            key=lambda f: (f[0].limit_on, f[1].shipping_bill_number, str(f[1].declaration_id))
        )
        out: list[RawAlert] = []
        for risk, row, owed in found[:MAX_PER_SOURCE]:
            listed = risk.reason is CautionRiskReason.CAUTION_LIST
            rule = caution.label if listed else caution.restriction_label
            out.append(
                RawAlert(
                    kind=AlertKind.PROCEEDS_CAUTION_RISK,
                    severity=risk.severity,
                    subject_type=SUBJECT_TYPE,
                    subject_id=row.declaration_id,
                    subject_ref=row.shipping_bill_number,
                    href=countdown_href(row.declaration_id),
                    due_on=risk.limit_on,
                    params={
                        "ref": row.shipping_bill_number,
                        "date": day_text(risk.limit_on),
                        "customer": row.customer_name or PROCEEDS_CAUTION_TEXT["no_customer"],
                        "amount": _amount_text(actx, owed),
                        "rule": rule or caution.label,
                    },
                    # The first currency with money outstanding; the feed hides the amount from
                    # members who can't see money.
                    amount=owed[0],
                )
            )
        return out


register(ProceedsCautionSource())
