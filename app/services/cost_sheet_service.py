"""Cost sheets (QUO-03, ADR 0086): the stateless calculator and the sheet stored per quotation.

The arithmetic is `app/services/costing.py` (pure). This service adds what needs the workspace:
export incentives are checked against the tenant's country pack (ADR 0045), missing exchange
rates are taken from the workspace's recorded rates (`fx_rates`, the newest within
`FX_MAX_AGE_DAYS`, with its date shown), and "apply" writes the prices at the quotation's Incoterm
onto a draft quotation (freight and insurance as its charges, ADR 0023).

Costs and margins: only roles that may see costs (ADR 0025) read or write a sheet.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core import clock, copy
from app.core.access_policy import FieldClass, SensitiveResource
from app.core.constants import AuditAction, TradeDirection
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.order_constants import CostSource, IncotermCode
from app.core.sales_constants import FX_MAX_AGE_DAYS, CostStage, FxSource
from app.models.orders import Quotation, QuotationLine
from app.models.sales import QuotationCostSheet
from app.packs.registry import get_pack
from app.schemas.sales import (
    CostComponentRead,
    CostElementIn,
    CostingRequest,
    CostingResultRead,
    CostLineRead,
    CostSheetLineRead,
    CostSheetPut,
    CostSheetRead,
    FxUsed,
    IncentiveAmountRead,
    IncentiveProgramRead,
    IncentiveRateIn,
    LadderTermRead,
    LineMarginRead,
)
from app.services import costing
from app.services.order_states import QUOTATION_EDITABLE
from app.services.order_support import OrderBase, today
from app.services.payments.matching import FxRate as RecordedRate
from app.services.payments.matching import find_rate
from app.services.pricing import ChargeRule, charge_rules, round_money

SUBJECT = "quotation"
UNIT_PRICE_QUANTUM = Decimal("0.0001")


def _error(exc: costing.CostingError) -> UnprocessableError:
    return UnprocessableError(exc.message, details={"code": exc.code, **_params(exc.params)})


def _params(params: dict[str, object]) -> dict[str, str]:
    # `code` is the stable error code; an element's own code travels as `element`.
    return {("element" if k == "code" else k): str(v) for k, v in params.items()}


def result_read(result: costing.CostingResult) -> CostingResultRead:
    return CostingResultRead(
        currency=result.currency,
        minor_units=result.minor_units,
        ladder=[
            LadderTermRead(
                incoterm=t.incoterm,
                selected=t.selected,
                lines=[
                    CostLineRead(
                        ref=ln.ref,
                        quantity=ln.quantity,
                        unit=ln.unit,
                        unit_price=ln.unit_price,
                        line_total=ln.line_total,
                        unit_cost=ln.unit_cost,
                    )
                    for ln in t.lines
                ],
                components=[
                    CostComponentRead(
                        code=c.code,
                        stage=c.stage,
                        label=c.label,
                        amount=c.amount,
                        percent=c.percent,
                    )
                    for c in t.components
                ],
                cost_total=t.cost_total,
                percent_total=t.percent_total,
                price_total=t.price_total,
                margin_amount=t.margin_amount,
                margin_pct=t.margin_pct,
                incentives=[
                    IncentiveAmountRead(
                        code=i.code, name=i.name, rate_pct=i.rate_pct, amount=i.amount
                    )
                    for i in t.incentives
                ],
                incentives_total=t.incentives_total,
                margin_with_incentives=t.margin_with_incentives,
                margin_with_incentives_pct=t.margin_with_incentives_pct,
            )
            for t in result.terms
        ],
        margins=[
            LineMarginRead(ref=m.ref, margin_pct=m.margin_pct, from_target=m.from_target)
            for m in result.margins
        ],
        fx=[
            FxUsed(
                base=r.base,
                quote=r.quote,
                rate=r.rate,
                source=FxSource(r.source),
                rate_date=r.rate_date,
            )
            for r in result.fx_used
        ],
    )


def _element(e: CostElementIn) -> costing.ElementIn:
    return costing.ElementIn(
        code=e.code,
        basis=e.basis,
        amount=e.amount,
        currency=e.currency,
        rate_pct=e.rate_pct,
        cover_pct=e.cover_pct,
        stage=e.stage,
        line=e.line,
        label=e.label,
    )


class CostSheetService(OrderBase):
    RESOURCE = SensitiveResource.COST_SHEET

    # ------------------------------------------------------------ the calculator

    def _ensure_costs(self) -> None:
        """A cost sheet is costs and the margin they leave (ADR 0025, 0145)."""
        if not (self._sees(FieldClass.COST) and self._sees(FieldClass.MARGIN)):
            raise PermissionDeniedError(
                copy.COMPOSE["costs_hidden"], details={"code": "costs_hidden"}
            )

    async def calculate(self, data: CostingRequest) -> CostingResultRead:
        self._ensure_costs()
        result, _ = await self._run(
            currency=data.currency,
            incoterm=data.incoterm,
            lines=[
                costing.CostLineIn(
                    quantity=ln.quantity,
                    unit=ln.unit,
                    unit_cost=ln.unit_cost,
                    packing_cost=ln.packing_cost,
                    cost_currency=ln.cost_currency,
                    target_unit_price=ln.target_unit_price,
                    ref=ln.ref,
                )
                for ln in data.lines
            ],
            options=data,
            direction=TradeDirection.EXPORT,
        )
        return result_read(result)

    async def _run(
        self,
        *,
        currency: str,
        incoterm: IncotermCode | None,
        lines: Sequence[costing.CostLineIn],
        options: CostingRequest | CostSheetPut,
        direction: TradeDirection,
    ) -> tuple[costing.CostingResult, list[costing.IncentiveIn]]:
        incentives = await self._incentives(options.incentives, direction)
        given = [costing.FxRateIn(r.base, r.quote, r.rate) for r in options.fx_rates]
        wanted = {ln.cost_currency for ln in lines if ln.cost_currency} | {
            e.currency for e in options.elements if e.currency
        }
        rates = [*given, *await self._recorded_rates(currency, wanted, given)]
        try:
            result = costing.calculate(
                costing.CostingInput(
                    currency=currency,
                    lines=lines,
                    elements=[_element(e) for e in options.elements],
                    margin_pct=options.margin_pct,
                    target_incoterm=options.target_incoterm,
                    incoterm=incoterm,
                    fx_rates=rates,
                    incentives=incentives,
                )
            )
        except costing.CostingError as exc:
            raise _error(exc) from exc
        return result, incentives

    async def _incentives(
        self, rates: Sequence[IncentiveRateIn], direction: TradeDirection
    ) -> list[costing.IncentiveIn]:
        """Export incentives are pack data (ADR 0045): the programme must be one of the
        workspace's country pack; the rate is what the person enters."""
        if not rates:
            return []
        if direction is not TradeDirection.EXPORT:
            raise UnprocessableError(
                copy.COSTING["incentive_needs_export"], details={"code": "incentive_needs_export"}
            )
        pack = get_pack(await self._country())
        out: list[costing.IncentiveIn] = []
        for r in rates:
            program = pack.incentive_program(r.code)
            if program is None or program.direction is not TradeDirection.EXPORT:
                raise UnprocessableError(
                    copy.COSTING["incentive_unknown"].format(code=r.code),
                    details={"code": "incentive_unknown", "program": r.code},
                )
            out.append(costing.IncentiveIn(program.code, program.name, r.rate_pct))
        return out

    async def _country(self) -> str | None:
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        return tenant.country if tenant is not None else None

    async def _recorded_rates(
        self, currency: str, wanted: set[str], given: Sequence[costing.FxRateIn]
    ) -> list[costing.FxRateIn]:
        """The workspace's latest recorded rate for each cost currency no rate was given for."""
        have = {r.base for r in given if r.quote == currency} | {
            r.quote for r in given if r.base == currency
        }
        missing = sorted(c for c in wanted if c != currency and c not in have)
        if not missing:
            return []
        on = today()
        rows = await self._sales.fx_rates.around(
            [*missing, currency], on=on, max_age_days=FX_MAX_AGE_DAYS
        )
        recorded = [RecordedRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows]
        out: list[costing.FxRateIn] = []
        for cur in missing:
            found = find_rate(recorded, cur, currency, on, max_age_days=FX_MAX_AGE_DAYS)
            if found is not None:
                out.append(
                    costing.FxRateIn(
                        cur,
                        currency,
                        found.rate,
                        source=FxSource.FX_TABLE.value,
                        rate_date=found.rate_date,
                    )
                )
        return out

    # ------------------------------------------------------------ the sheet of a quotation

    async def get_sheet(self, quotation_id: uuid.UUID) -> CostSheetRead:
        self._ensure_costs()
        quotation = await self._quotation(quotation_id)
        sheet = await self._sales.cost_sheets.for_quotation(quotation.id)
        lines = await self._r.quotation_lines.for_parent(quotation.id)
        return await self._read(quotation, sheet, lines)

    async def put_sheet(
        self, quotation_id: uuid.UUID, data: CostSheetPut, *, expected_version: int
    ) -> CostSheetRead:
        self._ensure_costs()
        quotation = await self._quotation(quotation_id, lock=True)
        self._ensure_live(quotation)
        sheet = await self._sales.cost_sheets.for_quotation(quotation.id, lock=True)
        ensure_version(expected_version, sheet.version if sheet is not None else 0)
        if data.apply_to_quotation and quotation.status not in QUOTATION_EDITABLE:
            raise ConflictError(
                copy.COSTING["apply_needs_draft"],
                details={"code": "apply_needs_draft", "status": quotation.status},
            )
        lines = await self._r.quotation_lines.for_parent(quotation.id)
        by_id = {ln.id: ln for ln in lines}
        seen: set[uuid.UUID] = set()
        for sl in data.lines:
            if sl.quotation_line_id in seen:
                raise UnprocessableError(
                    copy.COSTING["sheet_lines"], details={"code": "sheet_lines"}
                )
            seen.add(sl.quotation_line_id)
            if sl.quotation_line_id not in by_id:
                raise UnprocessableError(
                    copy.COSTING["sheet_line_unknown"].format(line=sl.quotation_line_id),
                    details={"code": "sheet_line_unknown"},
                )
        costed = [by_id[sl.quotation_line_id] for sl in data.lines]
        result, incentives = await self._run(
            currency=quotation.currency,
            incoterm=IncotermCode(quotation.incoterm) if quotation.incoterm else None,
            lines=[
                costing.CostLineIn(
                    quantity=q.quantity,
                    unit=q.unit,
                    unit_cost=sl.unit_cost,
                    packing_cost=sl.packing_cost,
                    cost_currency=sl.cost_currency,
                    target_unit_price=sl.target_unit_price,
                    ref=str(q.id),
                )
                for sl, q in zip(data.lines, costed, strict=True)
            ],
            options=data,
            direction=TradeDirection(quotation.trade_direction),
        )
        now = clock.now()
        values: dict[str, Any] = {
            "currency": quotation.currency,
            "margin_pct": data.margin_pct,
            "target_incoterm": data.target_incoterm.value if data.target_incoterm else None,
            "lines": [
                {
                    **sl.model_dump(mode="json"),
                    "line_no": q.line_no,
                }
                for sl, q in zip(data.lines, costed, strict=True)
            ],
            "elements": [e.model_dump(mode="json", exclude_none=True) for e in data.elements],
            "fx_rates": [r.model_dump(mode="json") for r in data.fx_rates],
            "incentives": [
                {"code": i.code, "name": i.name, "rate_pct": format(i.rate_pct, "f")}
                for i in incentives
            ],
            "result": result_read(result).model_dump(mode="json"),
            "computed_at": now,
        }
        created = sheet is None
        if sheet is None:
            sheet = await self._sales.cost_sheets.add(
                QuotationCostSheet(
                    tenant_id=self._ctx.tenant_id,
                    quotation_id=quotation.id,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    version=1,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(sheet, key, value)
            sheet.version += 1
            sheet.updated_by = self._ctx.actor_id
        changes: dict[str, Any] = {
            "cost_sheet": {"from": None if created else "saved", "to": "saved"}
        }
        if data.apply_to_quotation:
            changes |= await self._apply(quotation, lines, costed, result)
            sheet.applied_at = now
        await self._sales.cost_sheets.flush()
        await self._sales.cost_sheets.refresh(sheet)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Saved the cost sheet of quotation {quotation.ref} r{quotation.revision}"
            + (" and applied its prices" if data.apply_to_quotation else ""),
            event="quotation.costed",
            # Events never carry costs or margins (ADR 0025).
            payload={
                "ref": quotation.ref,
                "revision": quotation.revision,
                "applied": data.apply_to_quotation,
            },
            changes=changes,
        )
        return await self._read(
            quotation, sheet, await self._r.quotation_lines.for_parent(quotation.id)
        )

    async def _apply(
        self,
        quotation: Quotation,
        lines: list[QuotationLine],
        costed: list[QuotationLine],
        result: costing.CostingResult,
    ) -> dict[str, Any]:
        """Write the prices at the quotation's Incoterm onto it: each line's goods price and cost
        per unit (4 decimals); freight and insurance as the quotation's own charges when its
        Incoterm carries them separately (ADR 0023 §5)."""
        incoterm = IncotermCode(quotation.incoterm) if quotation.incoterm else IncotermCode.FOB
        term = result.term(incoterm)
        freight_rule, insurance_rule = charge_rules(incoterm)
        separate_freight = freight_rule is ChargeRule.REQUIRED
        separate_insurance = insurance_rule is not ChargeRule.FORBIDDEN
        freight_total = Decimal(0)
        insurance_total = Decimal(0)
        for q, priced in zip(costed, term.lines, strict=True):
            freight = (
                priced.exact_by_stage.get(CostStage.CARRIAGE, Decimal(0))
                if separate_freight
                else Decimal(0)
            )
            insurance = (
                priced.exact_by_stage.get(CostStage.INSURANCE, Decimal(0))
                if separate_insurance
                else Decimal(0)
            )
            freight_total += freight
            insurance_total += insurance
            q.unit_price = ((priced.exact_price - freight - insurance) / q.quantity).quantize(
                UNIT_PRICE_QUANTUM, rounding=ROUND_HALF_UP
            )
            q.unit_cost = ((priced.exact_cost - freight - insurance) / q.quantity).quantize(
                UNIT_PRICE_QUANTUM, rounding=ROUND_HALF_UP
            )
            q.cost_source = CostSource.MANUAL.value
            q.cost_source_ref = copy.COSTING_REF
        before = {
            "freight_amount": quotation.freight_amount,
            "insurance_amount": quotation.insurance_amount,
            "insurance_rate_pct": quotation.insurance_rate_pct,
        }
        quotation.freight_amount = (
            round_money(freight_total, quotation.currency) if separate_freight else None
        )
        quotation.insurance_rate_pct = None
        quotation.insurance_amount = (
            round_money(insurance_total, quotation.currency)
            if separate_insurance and insurance_total > 0
            else None
        )
        self._reprice(quotation, lines)
        changes: dict[str, Any] = {"lines": {"changed": True}}
        for key, old in before.items():
            new = getattr(quotation, key)
            if old != new:
                changes[key] = {
                    "from": None if old is None else format(old, "f"),
                    "to": None if new is None else format(new, "f"),
                }
        changes |= self._reset_stale_approval(quotation)
        self._touch(quotation)
        return changes

    # ------------------------------------------------------------ helpers

    async def _quotation(self, quotation_id: uuid.UUID, *, lock: bool = False) -> Quotation:
        quotation = await self._r.quotations.get_one(quotation_id, lock=lock)
        if quotation is None:
            raise NotFoundError(
                copy.ORDERS["quotation_not_found"], context={"quotation_id": str(quotation_id)}
            )
        return quotation

    async def _read(
        self,
        quotation: Quotation,
        sheet: QuotationCostSheet | None,
        lines: list[QuotationLine],
    ) -> CostSheetRead:
        pack = get_pack(await self._country())
        available = [
            IncentiveProgramRead(code=p.code, name=p.name)
            for p in pack.incentive_programs
            if p.direction is TradeDirection.EXPORT
        ]
        if sheet is None:
            return CostSheetRead(
                quotation_id=quotation.id,
                exists=False,
                currency=quotation.currency,
                incoterm=IncotermCode(quotation.incoterm) if quotation.incoterm else None,
                margin_pct=None,
                target_incoterm=None,
                lines=[
                    CostSheetLineRead(
                        quotation_line_id=ln.id,
                        line_no=ln.line_no,
                        description=ln.description,
                        quantity=ln.quantity,
                        unit=ln.unit,
                        unit_cost=ln.unit_cost or Decimal(0),
                        packing_cost=Decimal(0),
                        cost_currency=None,
                        target_unit_price=None,
                    )
                    for ln in lines
                ],
                elements=[],
                fx_rates=[],
                incentives=[],
                result=None,
                computed_at=None,
                applied_at=None,
                version=0,
                available_incentives=available,
            )
        by_id = {ln.id: ln for ln in lines}
        by_no = {ln.line_no: ln for ln in lines}
        out_lines: list[CostSheetLineRead] = []
        for raw in sheet.lines:
            # Lines replaced by an edit get new ids; fall back to the line number.
            q = by_id.get(uuid.UUID(str(raw["quotation_line_id"]))) or by_no.get(
                int(raw.get("line_no", 0))
            )
            if q is None:
                continue
            out_lines.append(
                CostSheetLineRead(
                    quotation_line_id=q.id,
                    line_no=q.line_no,
                    description=q.description,
                    quantity=q.quantity,
                    unit=q.unit,
                    unit_cost=Decimal(str(raw.get("unit_cost") or "0")),
                    packing_cost=Decimal(str(raw.get("packing_cost") or "0")),
                    cost_currency=raw.get("cost_currency"),
                    target_unit_price=(
                        Decimal(str(raw["target_unit_price"]))
                        if raw.get("target_unit_price") is not None
                        else None
                    ),
                )
            )
        return CostSheetRead(
            quotation_id=quotation.id,
            exists=True,
            currency=sheet.currency,
            incoterm=IncotermCode(quotation.incoterm) if quotation.incoterm else None,
            margin_pct=sheet.margin_pct,
            target_incoterm=IncotermCode(sheet.target_incoterm) if sheet.target_incoterm else None,
            lines=out_lines,
            elements=list(sheet.elements),
            fx_rates=list(sheet.fx_rates),
            incentives=list(sheet.incentives),
            result=CostingResultRead.model_validate(sheet.result) if sheet.result else None,
            computed_at=sheet.computed_at,
            applied_at=sheet.applied_at,
            version=sheet.version,
            available_incentives=available,
        )
