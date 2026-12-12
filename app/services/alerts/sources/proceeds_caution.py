"""Unrealised export proceeds near the regulator's limit (#885): one `proceeds_caution_risk` alert
per open shipping bill with money outstanding, by `export_proceeds_rules.caution_risk` over the
rows of the export proceeds countdown (#865). A warning within 30 days of the pack's limit,
critical once it has passed or the bill is in the `caution` band. Read-only.

Money at risk (#998) reads `money_lines`: one line per bill and currency owed (#1058).

A pack with neither limit (most packs today) or no realisation scheme raises nothing and runs no
query. Entity scope applies through the session, as for every source."""

from __future__ import annotations

from dataclasses import dataclass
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
# --- #1058 on a money-at-risk line for a further currency of a bill owed in several: the bill's
# first currency (the feed alert's). The line's key gains its own currency (`money_key_for`).
PRIMARY_CURRENCY_PARAM = "primary_currency"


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
        """The alerts feed: one alert per bill. Its text names every currency owed; its amount is
        the first one (the feed carries one amount, and hides it from members who can't see
        money)."""
        return [
            _alert(actx, bill, bill.owed[0], primary=True) for bill in await self._bills(db, actx)
        ]

    async def money_lines(self, db: DbSession, actx: AlertContext) -> list[RawAlert]:
        """--- #1058 money at risk: one alert per bill and currency owed (USD 5,000 and EUR 2,000
        give two), each with its own amount, the shape `proceeds_deadline` lines have. The first
        currency's alert is the feed's own; each further one carries `PRIMARY_CURRENCY_PARAM`."""
        return [
            _alert(actx, bill, owed, primary=index == 0)
            for bill in await self._bills(db, actx)
            for index, owed in enumerate(bill.owed)
        ]

    async def _bills(self, db: DbSession, actx: AlertContext) -> list[_Bill]:
        """The bills at risk, most urgent first, at most `MAX_PER_SOURCE`."""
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
        found: list[_Bill] = []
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
            if risk is not None and owed:
                listed = risk.reason is CautionRiskReason.CAUTION_LIST
                rule = caution.label if listed else caution.restriction_label
                found.append(_Bill(risk, row, owed, rule or caution.label))
        # Most urgent first: the earliest limit date.
        found.sort(
            key=lambda b: (b.risk.limit_on, b.row.shipping_bill_number, str(b.row.declaration_id))
        )
        return found[:MAX_PER_SOURCE]


@dataclass(frozen=True)
class _Bill:
    risk: CautionRisk
    row: ExportProceedsRow
    owed: list[tuple[str, Decimal]]  # every currency with money outstanding, by code
    rule: str


def _alert(
    actx: AlertContext, bill: _Bill, amount: tuple[str, Decimal], *, primary: bool
) -> RawAlert:
    row = bill.row
    params = {
        "ref": row.shipping_bill_number,
        "date": day_text(bill.risk.limit_on),
        "customer": row.customer_name or PROCEEDS_CAUTION_TEXT["no_customer"],
        "amount": _amount_text(actx, bill.owed),
        "rule": bill.rule,
    }
    if not primary:
        params[PRIMARY_CURRENCY_PARAM] = bill.owed[0][0]
    return RawAlert(
        kind=AlertKind.PROCEEDS_CAUTION_RISK,
        severity=bill.risk.severity,
        subject_type=SUBJECT_TYPE,
        subject_id=row.declaration_id,
        subject_ref=row.shipping_bill_number,
        href=countdown_href(row.declaration_id),
        due_on=bill.risk.limit_on,
        params=params,
        amount=amount,
    )


register(ProceedsCautionSource())
