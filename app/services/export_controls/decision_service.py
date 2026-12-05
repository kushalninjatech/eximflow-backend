"""Export-control decisions and checks on sales orders and export declarations (SO-02i; #116,
ADR 0284).

A person decides, per sales-order line and regime the seller entity's pack declares: no licence
needed (with the reason), or the licence that covers it; for a product not on the list, the
catch-all answers, and an owner-level override (`approvals:decide`, with the reason) of a "yes".
Nothing is decided automatically and nothing is reported to an authority.

The same evaluation (`evaluation.py`) answers the order's export-control tab, refuses confirming
the order (`ExportControlConfirmGuard`) and refuses filing the shipment's export declaration (409
`export_control_unresolved`). A workspace whose seller pack declares no regime is never checked.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version, parse_if_match
from app.core.permissions import Permission
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.core.tenancy import TenantContext
from app.models.export_controls import ExportControlDecision, ExportLicence
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_control_decisions import (
    ExportControlDecisionRepository,
    ExportControlLookups,
)
from app.repositories.export_controls import ExportControlClassificationRepository
from app.repositories.identity import TenantRepository
from app.repositories.payments import FxRateRepository
from app.schemas.common import StrictModel
from app.schemas.money import Reason
from app.services.export_controls import ExportLicenceStatus, evaluation
from app.services.export_controls.evaluation import (
    CATCH_ALL_KEYS,
    CheckFacts,
    CheckStatus,
    ClassFact,
    DecisionFact,
    LicenceFact,
    LineFact,
    LineResult,
    catch_all_flagged,
    problems,
)
from app.services.export_controls.licence_service import licence_status
from app.services.order_states import SALES_ORDER_OPEN, label
from app.services.payments.matching import FxRate
from app.services.payments_support import tenant_today
from app.services.record_support import jsonable

SUBJECT = "sales_order"
UNRESOLVED = "export_control_unresolved"


# ---------------------------------------------------------------- API shapes


class CatchAllAnswers(StrictModel):
    """The catch-all questions for a product not on the list: is there a military end use, a
    concern about weapons of mass destruction, a sanctioned end user?"""

    military_end_use: bool
    wmd_concern: bool
    sanctioned_end_user: bool


class ExportControlDecisionPut(StrictModel):
    """The decision for one line under one regime. A listed product: `licence_required: false`
    with the `reason`, or `true` with the `licence_id` that covers it. A product not on the list:
    the `catch_all` answers; a "yes" waits for `override: true` with the `reason` from someone who
    decides approvals."""

    licence_required: bool
    licence_id: uuid.UUID | None = None
    reason: Reason | None = None
    catch_all: CatchAllAnswers | None = None
    override: bool = False


class ExportControlDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sales_order_id: uuid.UUID
    sales_order_line_id: uuid.UUID
    regime: str
    product_id: uuid.UUID
    # The product's classification code when decided (None: not listed).
    code: str | None
    licence_required: bool
    licence_id: uuid.UUID | None
    reason: str | None
    catch_all: dict[str, bool] | None
    decided_by: uuid.UUID | None
    decided_at: datetime
    overridden_by: uuid.UUID | None
    overridden_at: datetime | None
    version: int


class ExportControlLineStatus(BaseModel):
    line_id: uuid.UUID
    line_no: int
    product_id: uuid.UUID | None
    regime: str
    # The product's code under the regime (None: not listed, or not classified).
    code: str | None
    # None: not classified under the regime.
    not_listed: bool | None
    status: CheckStatus
    # The decision on file for the line and regime (it may be for another product or code).
    decision: ExportControlDecisionRead | None


class ExportControlStatusRead(BaseModel):
    """Where the order's lines stand under each regime the seller's pack declares (none: the
    order isn't checked). `ok` is true when every line may go ahead."""

    sales_order_id: uuid.UUID
    regimes: list[str]
    destination_country: str | None
    end_user_id: uuid.UUID | None
    ok: bool
    lines: list[ExportControlLineStatus]


# ---------------------------------------------------------------- the service


@dataclass(frozen=True)
class ExportControlRepositories:
    decisions: ExportControlDecisionRepository
    lookups: ExportControlLookups
    classifications: ExportControlClassificationRepository
    fx_rates: FxRateRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository


@dataclass(frozen=True)
class _Checked:
    regimes: tuple[str, ...]
    destination: str | None
    end_user_id: uuid.UUID | None
    results: list[LineResult]


class ExportControlDecisionService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ExportControlRepositories,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def status(self, order_id: uuid.UUID) -> ExportControlStatusRead:
        so = await self._order(order_id)
        lines = await self._r.lookups.order_lines(so.id)
        checked = await self._check_order(so, lines)
        decisions = {
            (d.sales_order_line_id, d.regime): d
            for d in await self._r.decisions.for_lines([ln.id for ln in lines])
        }
        out: list[ExportControlLineStatus] = []
        for r in checked.results:
            decision = decisions.get((r.line_id, r.regime))
            out.append(
                ExportControlLineStatus(
                    line_id=r.line_id,
                    line_no=r.line_no,
                    product_id=r.product_id,
                    regime=r.regime,
                    code=r.code,
                    not_listed=r.not_listed,
                    status=r.status,
                    decision=(
                        ExportControlDecisionRead.model_validate(decision) if decision else None
                    ),
                )
            )
        return ExportControlStatusRead(
            sales_order_id=so.id,
            regimes=list(checked.regimes),
            destination_country=checked.destination,
            end_user_id=checked.end_user_id,
            ok=all(r.status is CheckStatus.OK for r in checked.results),
            lines=out,
        )

    # ---------------------------------------------------------------- the checks

    async def ensure_order_clear(self, order_id: uuid.UUID) -> None:
        """409 `export_control_unresolved` while a line of the order may not go ahead."""
        so = await self._order(order_id)
        checked = await self._check_order(so, await self._r.lookups.order_lines(so.id))
        found = problems(checked.results)
        if found:
            raise ConflictError(
                copy.EXPORT_CONTROL_CHECKS["unresolved_order"],
                context={"sales_order_id": str(so.id)},
                details={"code": UNRESOLVED, "problems": found},
            )

    async def ensure_shipment_clear(self, shipment_id: uuid.UUID) -> None:
        """Before an export declaration is filed: 409 `export_control_unresolved` while a line of
        the shipment may not go ahead (its decisions are its sales-order lines')."""
        shipment = await self._r.lookups.shipment(shipment_id)
        if shipment is None or shipment.trade_direction != TradeDirection.EXPORT.value:
            return
        checked = await self._check_shipment(shipment)
        found = problems(checked.results)
        if found:
            raise ConflictError(
                copy.EXPORT_CONTROL_CHECKS["unresolved_declaration"],
                context={"shipment_id": str(shipment.id)},
                details={"code": UNRESOLVED, "problems": found},
            )

    # ---------------------------------------------------------------- the decision

    async def decide(
        self,
        order_id: uuid.UUID,
        line_id: uuid.UUID,
        regime: str,
        data: ExportControlDecisionPut,
        *,
        if_match: str | None,
    ) -> ExportControlDecisionRead:
        so = await self._order(order_id, lock=True)
        if so.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        if so.status not in SALES_ORDER_OPEN:
            raise ConflictError(
                copy.EXPORT_CONTROL_CHECKS["order_not_open"].format(
                    status=label(so.status).lower()
                ),
                details={"code": "order_not_open", "status": so.status},
            )
        line = next(
            (ln for ln in await self._r.lookups.order_lines(so.id) if ln.id == line_id), None
        )
        if line is None:
            raise NotFoundError(
                copy.EXPORT_CONTROL_CHECKS["line_not_found"], context={"line_id": str(line_id)}
            )
        key = regime.strip().upper()
        today = await self._today()
        country = await self._seller_country(so.entity_id)
        found = next((r for r in evaluation.seller_regimes(country, today) if r.code == key), None)
        if found is None:
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["regime_unknown"].format(regime=key or regime),
                context={"regime": key},
                details={"code": "export_control_regime_unknown"},
            )
        if line.product_id is None:
            raise self._unprocessable("line_has_no_product", "line_has_no_product")
        cls = await self._r.classifications.live_for(line.product_id, key)
        if cls is None:
            raise ConflictError(
                copy.EXPORT_CONTROL_CHECKS["product_not_classified"].format(regime=found.name),
                context={"product_id": str(line.product_id), "regime": key},
                details={"code": "product_not_classified"},
            )
        existing = await self._r.decisions.get_for(line.id, key, lock=True)
        if existing is not None:
            ensure_version(parse_if_match(if_match), existing.version)
        answers = data.catch_all.model_dump() if data.catch_all is not None else None
        flagged = catch_all_flagged(answers)
        await self._check(data, so=so, regime=key, listed=not cls.not_listed, flagged=flagged)

        now = clock.now()
        values: dict[str, Any] = {
            "product_id": line.product_id,
            "code": cls.code,
            "licence_required": data.licence_required,
            "licence_id": data.licence_id,
            "reason": data.reason,
            "catch_all": answers,
            "decided_by": self._ctx.actor_id,
            "decided_at": now,
            "overridden_by": self._ctx.actor_id if data.override else None,
            "overridden_at": now if data.override else None,
        }
        before = self._audit_view(existing) if existing is not None else {}
        if existing is None:
            row = await self._r.decisions.add(
                ExportControlDecision(
                    tenant_id=self._ctx.tenant_id,
                    sales_order_id=so.id,
                    sales_order_line_id=line.id,
                    regime=key,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    **values,
                )
            )
        else:
            row = existing
            for name, value in values.items():
                setattr(row, name, value)
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._r.decisions.flush()
        await self._r.decisions.refresh(row)
        diff = changes_between(before, self._audit_view(row))
        diff.pop("decided_at", None)
        diff.pop("overridden_at", None)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE if existing is None else AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=copy.EXPORT_CONTROL_CHECKS["decided"].format(
                line_no=line.line_no,
                ref=so.ref,
                regime=found.name,
                outcome=await self._outcome(row, flagged),
            )[:500],
            changes={f"export_control.{line.line_no}.{key}.{k}": v for k, v in diff.items()}
            or None,
        )
        await self._r.events.append(
            self._ctx,
            type="sales_order.export_control_decided",
            subject_type=SUBJECT,
            subject_id=so.id,
            payload={
                "sales_order_line_id": str(line.id),
                "line_no": line.line_no,
                "regime": key,
                "licence_required": row.licence_required,
                "licence_id": str(row.licence_id) if row.licence_id else None,
                "catch_all_flagged": flagged,
                "overridden": row.overridden_by is not None,
            },
        )
        return ExportControlDecisionRead.model_validate(row)

    async def _check(
        self,
        data: ExportControlDecisionPut,
        *,
        so: SalesOrder,
        regime: str,
        listed: bool,
        flagged: bool,
    ) -> None:
        """Who may write it and whether it says what the line needs."""
        if data.override:
            if not flagged:
                raise self._unprocessable("override_unneeded", "export_control_override_unneeded")
            if Permission.APPROVALS_DECIDE not in self._permissions:
                raise PermissionDeniedError(
                    copy.EXPORT_CONTROL_CHECKS["override_forbidden"],
                    details={"code": "export_control_override_forbidden"},
                )
            if not data.reason:
                raise self._unprocessable(
                    "override_reason_required", "export_control_reason_required"
                )
        elif Permission.TRADE_WRITE not in self._permissions:
            raise PermissionDeniedError(
                copy.EXPORT_CONTROL_CHECKS["decision_forbidden"],
                details={"code": "export_control_decision_forbidden"},
            )
        if not listed and data.catch_all is None:
            raise self._unprocessable("catch_all_required", "export_control_catch_all_required")
        if not data.licence_required:
            if data.licence_id is not None:
                raise self._unprocessable("licence_unexpected", "export_control_licence_unexpected")
            if listed and not data.reason:
                raise self._unprocessable("reason_required", "export_control_reason_required")
            return
        if data.licence_id is None:
            raise self._unprocessable("licence_missing", "export_control_licence_missing")
        licence = (await self._r.lookups.licences([data.licence_id])).get(data.licence_id)
        if licence is None or licence.archived_at is not None or licence.entity_id != so.entity_id:
            raise UnprocessableError(
                copy.EXPORT_CONTROL_CHECKS["licence_not_found"],
                context={"licence_id": str(data.licence_id)},
                details={"code": "licence_not_found"},
            )
        if licence.regime != regime:
            raise UnprocessableError(
                copy.EXPORT_CONTROL_CHECKS["licence_regime_mismatch"].format(
                    licence_regime=licence.regime, regime=regime
                ),
                details={"code": "licence_regime_mismatch"},
            )

    async def _outcome(self, row: ExportControlDecision, flagged: bool) -> str:
        c = copy.EXPORT_CONTROL_CHECKS
        if flagged and row.overridden_by is not None:
            return c["outcome_override"].format(reason=row.reason or "")
        if flagged:
            return c["outcome_flagged"]
        if not row.licence_required:
            return c["outcome_no_licence"]
        if row.licence_id is not None:
            licence = (await self._r.lookups.licences([row.licence_id])).get(row.licence_id)
            if licence is not None:
                return c["outcome_licence"].format(number=licence.number)
        return c["outcome_licence_needed"]

    # ---------------------------------------------------------------- building the facts

    async def _check_order(self, so: SalesOrder, lines: Sequence[SalesOrderLine]) -> _Checked:
        """An export order's lines still to deliver, to the buyer in the buyer's country."""
        if so.trade_direction != TradeDirection.EXPORT.value:
            return _Checked((), None, None, [])
        drawn = await self._r.lookups.drawn_quantities(lines)
        facts = [
            fact
            for ln in lines
            if (fact := order_line_fact(ln, so.currency, drawn.get(ln.id, Decimal(0)))) is not None
        ]
        destination = await self._r.lookups.party_country(so.customer_id)
        return await self._evaluate(so.entity_id, destination, so.customer_id, facts)

    async def _check_shipment(self, shipment: Shipment) -> _Checked:
        """The shipment's lines, to its destination country and buyer; the decisions are those of
        the sales-order lines they came from."""
        lines = await self._r.lookups.shipment_lines(shipment.id)
        sources = await self._r.lookups.order_lines_by_id(
            [ln.sales_order_line_id for ln in lines if ln.sales_order_line_id is not None]
        )
        orders = await self._r.lookups.orders(sorted({s.sales_order_id for s in sources.values()}))
        facts: list[LineFact] = []
        for ln in lines:
            source = sources.get(ln.sales_order_line_id) if ln.sales_order_line_id else None
            order = orders.get(source.sales_order_id) if source is not None else None
            facts.append(shipment_line_fact(ln, source, order.currency if order else None))
        return await self._evaluate(
            shipment.entity_id, shipment.destination_country, shipment.customer_id, facts
        )

    async def _evaluate(
        self,
        entity_id: uuid.UUID,
        destination: str | None,
        end_user_id: uuid.UUID | None,
        lines: Sequence[LineFact],
    ) -> _Checked:
        today = await self._today()
        country = await self._seller_country(entity_id)
        regimes = tuple(r.code for r in evaluation.seller_regimes(country, today))
        if not regimes:
            return _Checked((), destination, end_user_id, [])
        products = sorted({ln.product_id for ln in lines if ln.product_id is not None})
        by_product = await self._r.classifications.for_products(products)
        classifications = {
            (c.product_id, c.regime): ClassFact(code=c.code, not_listed=c.not_listed)
            for rows in by_product.values()
            for c in rows
            if c.regime in regimes
        }
        rows = await self._r.decisions.for_lines(
            sorted({ln.decision_line_id for ln in lines if ln.decision_line_id is not None})
        )
        decisions = {
            (d.sales_order_line_id, d.regime): decision_fact(d) for d in rows if d.regime in regimes
        }
        licence_ids = sorted({d.licence_id for d in decisions.values() if d.licence_id})
        licences = {
            k: licence_fact(v, today)
            for k, v in (await self._r.lookups.licences(licence_ids)).items()
        }
        rates = await self._rates(
            [*(ln.currency for ln in lines), *(lic.currency for lic in licences.values())], today
        )
        results = evaluation.evaluate(
            CheckFacts(
                entity_id=entity_id,
                destination=destination,
                end_user_id=end_user_id,
                regimes=regimes,
                lines=tuple(lines),
                classifications=classifications,
                decisions=decisions,
                licences=licences,
                rates=tuple(rates),
                on=today,
            )
        )
        return _Checked(regimes, destination, end_user_id, results)

    async def _rates(self, currencies: Iterable[str | None], on: date) -> list[FxRate]:
        wanted = sorted({c for c in currencies if c})
        if len(wanted) < 2:
            return []
        rows = await self._r.fx_rates.around(wanted, on=on, max_age_days=FX_MAX_AGE_DAYS)
        return [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows]

    # ---------------------------------------------------------------- helpers

    async def _order(self, order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder:
        so = await self._r.lookups.order(order_id, lock=lock)
        if so is None:
            raise NotFoundError(
                copy.ORDERS["sales_order_not_found"],
                context={"sales_order_id": str(order_id)},
            )
        return so

    async def _today(self) -> date:
        return tenant_today(await self._r.tenants.get(self._ctx.tenant_id))

    async def _seller_country(self, entity_id: uuid.UUID | None) -> str | None:
        """The seller entity's country (its pack), else the workspace's."""
        country = await self._r.lookups.entity_country(entity_id)
        if country:
            return country
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        return tenant.country if tenant is not None else None

    @staticmethod
    def _unprocessable(message: str, code: str) -> UnprocessableError:
        return UnprocessableError(copy.EXPORT_CONTROL_CHECKS[message], details={"code": code})

    @staticmethod
    def _audit_view(row: ExportControlDecision) -> dict[str, Any]:
        return {
            f: jsonable(getattr(row, f))
            for f in (
                "product_id",
                "code",
                "licence_required",
                "licence_id",
                "reason",
                "catch_all",
                "decided_at",
                "overridden_by",
                "overridden_at",
            )
        }


# ---------------------------------------------------------------- rows to facts


def order_line_fact(
    line: SalesOrderLine, currency: str, drawn: Decimal = Decimal(0)
) -> LineFact | None:
    """What is left to deliver of an order line (None when it was cancelled in full), less what
    shipped lines already drew from a licence (`drawn`, in the line's unit: the licence's `*_used`
    counts it already); its value is the line total for that quantity."""
    open_qty = line.quantity - (line.cancelled_qty or Decimal(0))
    if open_qty <= 0:
        return None
    remaining = max(open_qty - drawn, Decimal(0))
    value = (
        line.line_total * remaining / line.quantity
        if line.line_total is not None and line.quantity > 0
        else None
    )
    return LineFact(
        line_id=line.id,
        decision_line_id=line.id,
        line_no=line.line_no,
        product_id=line.product_id,
        quantity=remaining,
        unit=line.unit,
        value=value,
        currency=currency if value is not None else None,
    )


def shipment_line_fact(
    line: ShipmentLine, source: SalesOrderLine | None, currency: str | None
) -> LineFact:
    """A shipment line's quantity and value (its own; else the order line's unit price for the
    shipped quantity, when both use one unit)."""
    value, value_currency = line.value_amount, line.value_currency
    if (value is None or value_currency is None) and source is not None:
        value, value_currency = None, None
        if source.unit_price is not None and source.unit == line.quantity_unit and currency:
            discount = (source.discount_pct or Decimal(0)) / Decimal(100)
            value = source.unit_price * line.quantity * (1 - discount)
            value_currency = currency
    return LineFact(
        line_id=line.id,
        decision_line_id=line.sales_order_line_id,
        line_no=line.line_no,
        product_id=line.product_id or (source.product_id if source is not None else None),
        quantity=line.quantity,
        unit=line.quantity_unit,
        value=value,
        currency=value_currency,
    )


def decision_fact(row: ExportControlDecision) -> DecisionFact:
    return DecisionFact(
        product_id=row.product_id,
        code=row.code,
        licence_required=row.licence_required,
        licence_id=row.licence_id,
        reason=row.reason,
        catch_all=row.catch_all,
        overridden=row.overridden_by is not None,
    )


def licence_fact(row: ExportLicence, today: date) -> LicenceFact:
    users = list(row.end_users or [])
    items = list(row.items or [])
    return LicenceFact(
        id=row.id,
        regime=row.regime,
        entity_id=row.entity_id,
        kind=row.kind,
        valid=row.archived_at is None and licence_status(row, today) is ExportLicenceStatus.VALID,
        countries=frozenset(row.countries or ()),
        end_users_named=bool(users),
        end_user_ids=frozenset(uuid.UUID(str(u["party_id"])) for u in users if u.get("party_id")),
        items_named=bool(items),
        item_codes=frozenset(str(i["code"]) for i in items if i.get("code")),
        item_products=frozenset(
            uuid.UUID(str(i["product_id"])) for i in items if i.get("product_id")
        ),
        currency=row.currency,
        value_balance=None if row.value_cap is None else row.value_cap - row.value_used,
        quantity_unit=row.quantity_unit,
        quantity_balance=(
            None if row.quantity_cap is None else row.quantity_cap - row.quantity_used
        ),
    )


__all__ = [
    "CATCH_ALL_KEYS",
    "UNRESOLVED",
    "CatchAllAnswers",
    "ExportControlDecisionPut",
    "ExportControlDecisionRead",
    "ExportControlDecisionService",
    "ExportControlLineStatus",
    "ExportControlRepositories",
    "ExportControlStatusRead",
    "decision_fact",
    "licence_fact",
    "order_line_fact",
    "shipment_line_fact",
]
