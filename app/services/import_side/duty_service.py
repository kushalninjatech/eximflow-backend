"""Duty and tax on an import customs declaration (#93, BM-114, CUS-07).

From the line values and the rates a person enters, compute each line's customs value on the pack's
basis, then every levy of the pack in order (`app.services.import_side.duties`), store the duty
lines and read the totals. A person's override of one levy amount is stored as `entered` and
survives every recompute. Only import declarations that aren't cleared can change; every write
leaves an audit entry and an event. Nothing is filed with customs (hard rule 9).
"""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, DutySource, TradeDirection
from app.core.customs_constants import CLEARED_DECLARATION_STATUSES, CustomsDeclarationStatus
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.rules_constants import FactStatus
from app.core.tenancy import TenantContext
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.import_side import CustomsDutyLine
from app.packs.facts import CUSTOMS_VALUE, CustomsValueRule
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
)
from app.repositories.import_duties import DutyComputeRepository
from app.schemas.import_duties import (
    DeclarationDutiesResult,
    DeclarationDutyLine,
    DutyOverride,
    LevyTotal,
    LineDuties,
)
from app.services.import_side import duties
from app.services.import_side.duties import DutyError, LineInput
from app.validators.arithmetic import round_money
from app.validators.iso import minor_units, validate_amount_precision

SUBJECT = "customs_declaration"
ZERO = Decimal(0)


class DutyService:
    def __init__(
        self,
        ctx: TenantContext,
        declarations: CustomsDeclarationRepository,
        lines: CustomsDeclarationLineRepository,
        duty_rows: DutyComputeRepository,
        lookup: CustomsLookupRepository,
        audit: AuditRepository,
        domain_events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._declarations = declarations
        self._lines = lines
        self._duties = duty_rows
        self._lookup = lookup
        self._audit = audit
        self._domain = domain_events

    # ---------------------------------------------------------------- reads

    async def get(self, declaration_id: uuid.UUID) -> tuple[DeclarationDutiesResult, int]:
        """The stored duties; the result and the declaration's version (for the ETag)."""
        declaration = await self._require(declaration_id)
        rule = self._rule(declaration, required=False)
        lines = await self._declaration_lines(declaration)
        rows = await self._duties.list_for_declaration(declaration.id)
        values = _stored_customs_values(rule, rows)
        return self._result(declaration, rule, lines, values, rows), declaration.version

    # ---------------------------------------------------------------- writes

    async def compute(
        self, declaration_id: uuid.UUID, *, expected_version: int
    ) -> tuple[DeclarationDutiesResult, int]:
        declaration = await self._require(declaration_id, lock=True)
        self._ensure_computable(declaration)
        ensure_version(expected_version, declaration.version)
        result = await self._recompute(declaration)
        await self._bump(declaration)
        await self._log(
            declaration,
            copy.CUSTOMS["duties_computed"].format(label=self._label(declaration)),
            "customs_declaration.duties_computed",
            payload={
                "duty_payable": str(result.duty_payable),
                "recoverable_tax": str(result.recoverable_tax),
                "currency": result.currency,
            },
        )
        return result, declaration.version

    async def override(
        self,
        declaration_id: uuid.UUID,
        line_id: uuid.UUID,
        levy_code: str,
        data: DutyOverride,
        *,
        expected_version: int,
    ) -> tuple[DeclarationDutiesResult, int]:
        declaration = await self._require(declaration_id, lock=True)
        self._ensure_computable(declaration)
        ensure_version(expected_version, declaration.version)
        line = next(
            (ln for ln in await self._declaration_lines(declaration) if ln.id == line_id), None
        )
        if line is None:
            raise NotFoundError(
                copy.CUSTOMS["duty_line_not_found"], context={"line_id": str(line_id)}
            )
        rule = self._rule(declaration, required=True)
        assert rule is not None
        code = levy_code.strip().upper()
        levy = next(
            ((n, lv) for n, lv in enumerate(rule.levies, start=1) if lv.code == code),
            None,
        )
        if levy is None:
            raise UnprocessableError(
                copy.CUSTOMS["duty_levy_unknown"].format(levy=code, country=declaration.country),
                details={"code": "duty_levy_unknown", "levy_code": code},
            )
        currency = declaration.base_currency
        if not validate_amount_precision(data.amount, currency).ok:
            digits = minor_units(currency)
            raise UnprocessableError(
                copy.CUSTOMS["duty_amount_precision"].format(currency=currency, digits=digits),
                details={"code": "duty_amount_precision", "currency": currency},
            )
        position, pack_levy = levy
        existing = next(
            (
                r
                for r in await self._duties.list_for_declaration(declaration.id)
                if r.declaration_line_id == line_id and r.levy_code == code
            ),
            None,
        )
        before = existing.amount if existing is not None else None
        before_source = existing.source if existing is not None else None
        if existing is None:
            await self._duties.add_all(
                [
                    CustomsDutyLine(
                        tenant_id=self._ctx.tenant_id,
                        declaration_line_id=line_id,
                        levy_code=code,
                        levy_name=pack_levy.name,
                        position=position,
                        base_amount=ZERO,
                        rate=None,
                        amount=data.amount,
                        currency=currency,
                        recoverable=pack_levy.recoverable,
                        source=DutySource.ENTERED.value,
                        fact_status=pack_levy.status.value,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                ]
            )
        else:
            existing.amount = data.amount
            existing.rate = None
            existing.source = DutySource.ENTERED.value
            existing.updated_by = self._ctx.actor_id
            await self._duties.flush()
        result = await self._recompute(declaration)
        await self._bump(declaration)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=declaration.id,
            summary=copy.CUSTOMS["duty_overridden"].format(
                label=self._label(declaration),
                levy=code,
                line_no=line.line_no,
                amount=f"{data.amount:f}",
                currency=currency,
            )[:500],
            changes={
                "amount": {
                    "from": None if before is None else f"{before:f}",
                    "to": f"{data.amount:f}",
                },
                "source": {"from": before_source, "to": DutySource.ENTERED.value},
                "reason": {"from": None, "to": data.reason},
                "levy_code": {"from": None, "to": code},
                "declaration_line_id": {"from": None, "to": str(line_id)},
            },
        )
        await self._domain.append(
            self._ctx,
            type="customs_declaration.duty_overridden",
            subject_type=SUBJECT,
            subject_id=declaration.id,
            payload={
                "shipment_id": str(declaration.shipment_id),
                "declaration_line_id": str(line_id),
                "levy_code": code,
                "amount": f"{data.amount:f}",
                "currency": currency,
                "reason": data.reason,
            },
        )
        return result, declaration.version

    # ---------------------------------------------------------------- computation

    async def _recompute(self, declaration: CustomsDeclaration) -> DeclarationDutiesResult:
        rule = self._rule(declaration, required=True)
        assert rule is not None
        lines = await self._declaration_lines(declaration)
        try:
            values = self._customs_values(declaration, rule, lines)
            shipment = await self._lookup.shipment(declaration.shipment_id)
            existing = await self._duties.list_for_declaration(declaration.id)
            entered = {
                (r.declaration_line_id, r.levy_code): r.amount
                for r in existing
                if r.source == DutySource.ENTERED.value
            }
            computed = duties.compute_levies(
                rule,
                declaration.base_currency,
                [
                    LineInput(
                        line_id=ln.id,
                        line_no=ln.line_no,
                        customs_value=values[ln.id],
                        levy_rates=_levy_rates(ln),
                        origin=_origin(ln),
                    )
                    for ln in lines
                ],
                entered,
                export_country=shipment.origin_country if shipment is not None else None,
            )
        except DutyError as error:
            raise _unprocessable(error) from None
        await self._duties.delete_pack_rows(declaration.id)
        kept = {
            (r.declaration_line_id, r.levy_code): r
            for r in existing
            if r.source == DutySource.ENTERED.value
        }
        new_rows: list[CustomsDutyLine] = []
        for line in computed:
            for levy in line.levies:
                row = kept.get((line.line_id, levy.levy_code))
                if row is not None:  # an entered amount wins; refresh what the pack gives
                    row.levy_name = levy.levy_name
                    row.position = levy.position
                    row.base_amount = levy.base_amount
                    row.recoverable = levy.recoverable
                    row.fact_status = levy.fact_status.value
                    continue
                new_rows.append(
                    CustomsDutyLine(
                        tenant_id=self._ctx.tenant_id,
                        declaration_line_id=line.line_id,
                        levy_code=levy.levy_code,
                        levy_name=levy.levy_name,
                        position=levy.position,
                        base_amount=levy.base_amount,
                        rate=levy.rate,
                        amount=levy.amount,
                        currency=declaration.base_currency,
                        recoverable=levy.recoverable,
                        source=DutySource.PACK.value,
                        fact_status=levy.fact_status.value,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                )
        await self._duties.add_all(new_rows)
        rows = await self._duties.fresh_for_declaration(declaration.id)
        return self._result(declaration, rule, lines, values, rows)

    def _customs_values(
        self,
        declaration: CustomsDeclaration,
        rule: CustomsValueRule,
        lines: list[CustomsDeclarationLine],
    ) -> dict[uuid.UUID, Decimal]:
        """Each line's customs value in the base currency: value x exchange rate, plus the
        freight and insurance the pack basis needs and the declared basis lacks, by value."""
        base = declaration.base_currency
        factor = self._factor(declaration)
        declared: list[Decimal] = []
        for line in lines:
            if line.value is None:
                raise DutyError("duty_line_value_missing", line_no=line.line_no)
            declared.append(round_money(line.value * factor, base))
        needed = duties.additions_needed(rule.basis, declaration.value_basis)
        total = ZERO
        for what in needed:
            total += self._addition(declaration, what, rule, factor)
        values = duties.customs_values(declared, total, base)
        return {line.id: value for line, value in zip(lines, values, strict=True)}

    @staticmethod
    def _factor(declaration: CustomsDeclaration) -> Decimal:
        if declaration.currency == declaration.base_currency:
            return Decimal(1)
        if declaration.currency is None or declaration.exchange_rate is None:
            raise DutyError("exchange_rate_missing", base_currency=declaration.base_currency)
        return declaration.exchange_rate

    @staticmethod
    def _addition(
        declaration: CustomsDeclaration, what: str, rule: CustomsValueRule, factor: Decimal
    ) -> Decimal:
        """Freight or insurance from `data[what]` ({"amount", "currency"}) in the base currency."""
        missing = DutyError(
            "customs_value_addition_missing",
            what=what,
            declared=declaration.value_basis,
            pack=rule.basis.value,
        )
        raw = declaration.data.get(what)
        if not isinstance(raw, dict) or raw.get("amount") in (None, ""):
            raise missing
        try:
            amount = Decimal(str(raw["amount"]).strip())
        except InvalidOperation:
            raise missing from None
        if not amount.is_finite() or amount < 0:
            raise missing
        currency = str(raw.get("currency") or "").strip().upper()
        base = declaration.base_currency
        if currency == base:
            return round_money(amount, base)
        if currency == declaration.currency:
            return round_money(amount * factor, base)
        raise DutyError(
            "customs_value_currency",
            what=what,
            currency=currency or "no currency",
            declaration_currency=declaration.currency,
            base_currency=base,
        )

    # ---------------------------------------------------------------- the read model

    def _result(
        self,
        declaration: CustomsDeclaration,
        rule: CustomsValueRule | None,
        lines: list[CustomsDeclarationLine],
        values: dict[uuid.UUID, Decimal],
        rows: list[CustomsDutyLine],
    ) -> DeclarationDutiesResult:
        by_line: dict[uuid.UUID, list[CustomsDutyLine]] = {}
        for row in rows:
            by_line.setdefault(row.declaration_line_id, []).append(row)
        out_lines = [
            LineDuties(
                line_id=ln.id,
                line_no=ln.line_no,
                customs_value=values.get(ln.id),
                duties=[DeclarationDutyLine.model_validate(r) for r in by_line.get(ln.id, [])],
            )
            for ln in lines
        ]
        amounts: dict[str, Decimal] = {}
        recoverable: dict[str, bool | None] = {}
        order: dict[str, int] = {}
        statuses: set[str] = set()
        for row in sorted(rows, key=lambda r: (r.position, r.levy_code)):
            amounts[row.levy_code] = amounts.get(row.levy_code, ZERO) + row.amount
            recoverable.setdefault(row.levy_code, row.recoverable)
            order.setdefault(row.levy_code, row.position)
            if row.fact_status is not None:
                statuses.add(row.fact_status)
        totals = [
            LevyTotal(levy_code=code, amount=amount, recoverable=recoverable[code])
            for code, amount in amounts.items()
        ]
        fact_status = (
            FactStatus.TO_VERIFY
            if FactStatus.TO_VERIFY.value in statuses
            else FactStatus.VERIFIED
            if statuses
            else None
        )
        return DeclarationDutiesResult(
            declaration_id=declaration.id,
            currency=declaration.base_currency,
            basis=rule.basis.value if rule is not None else None,
            value_total=sum(values.values(), ZERO),
            lines=out_lines,
            totals=totals,
            duty_payable=sum(amounts.values(), ZERO),
            recoverable_tax=sum((t.amount for t in totals if t.recoverable is True), ZERO),
            fact_status=fact_status,
        )

    # ---------------------------------------------------------------- helpers

    async def _require(
        self, declaration_id: uuid.UUID, *, lock: bool = False
    ) -> CustomsDeclaration:
        row = await (
            self._declarations.locked(declaration_id)
            if lock
            else self._declarations.get(declaration_id)
        )
        if row is None:
            raise NotFoundError(
                copy.CUSTOMS["declaration_not_found"],
                context={"declaration_id": str(declaration_id)},
            )
        return row

    @staticmethod
    def _ensure_computable(declaration: CustomsDeclaration) -> None:
        """Import declarations only; a cleared or cancelled one is locked. Checked before the
        version, so a repeated call with an old ETag gets the meaningful 409."""
        if declaration.trade_direction != TradeDirection.IMPORT.value:
            raise ConflictError(
                copy.CUSTOMS["declaration_not_import"], details={"code": "declaration_not_import"}
            )
        locked = {s.value for s in CLEARED_DECLARATION_STATUSES}
        locked.add(CustomsDeclarationStatus.CANCELLED.value)
        if declaration.status in locked:
            raise ConflictError(
                copy.CUSTOMS["declaration_locked"], details={"code": "declaration_locked"}
            )

    @staticmethod
    def _rule(declaration: CustomsDeclaration, *, required: bool) -> CustomsValueRule | None:
        on = declaration.declaration_date or clock.now().date()
        rule = get_pack(declaration.country).customs_value_on(on)
        if rule is None and required:
            raise UnprocessableError(
                copy.CUSTOMS["customs_value_rule_missing"],
                details={"code": "customs_value_rule_missing", "country": declaration.country},
            )
        return rule

    async def _declaration_lines(
        self, declaration: CustomsDeclaration
    ) -> list[CustomsDeclarationLine]:
        return (await self._lines.for_declarations([declaration.id]))[declaration.id]

    async def _bump(self, declaration: CustomsDeclaration) -> None:
        """A duty write is a change to the declaration: the next writer needs the new ETag."""
        declaration.version += 1
        declaration.updated_by = self._ctx.actor_id
        await self._declarations.flush()

    @staticmethod
    def _label(declaration: CustomsDeclaration) -> str:
        return f"{declaration.type_code} {declaration.number}".strip()

    async def _log(
        self,
        declaration: CustomsDeclaration,
        summary: str,
        event: str,
        *,
        payload: dict[str, Any],
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=declaration.id,
            summary=summary[:500],
        )
        await self._domain.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=declaration.id,
            payload={"shipment_id": str(declaration.shipment_id), **payload},
        )


def _stored_customs_values(
    rule: CustomsValueRule | None, rows: list[CustomsDutyLine]
) -> dict[uuid.UUID, Decimal]:
    """Each line's customs value as the last compute left it: the base of the first levy that is
    the customs value alone. Empty when nothing is stored or the pack has no such levy."""
    if rule is None:
        return {}
    plain = {
        lv.code for lv in rule.levies if lv.base == (CUSTOMS_VALUE,) and lv.base_uplift is None
    }
    out: dict[uuid.UUID, Decimal] = {}
    for row in sorted(rows, key=lambda r: r.position):
        if row.levy_code in plain:
            out.setdefault(row.declaration_line_id, row.base_amount)
    return out


def _levy_rates(line: CustomsDeclarationLine) -> dict[str, object]:
    raw = line.data.get("levy_rates")
    return dict(raw) if isinstance(raw, dict) else {}


def _origin(line: CustomsDeclarationLine) -> str | None:
    raw = line.data.get("origin_country")
    return raw.strip().upper() if isinstance(raw, str) and raw.strip() else None


def _unprocessable(error: DutyError) -> UnprocessableError:
    message = copy.CUSTOMS[error.code].format(**error.params)
    return UnprocessableError(message, details={"code": error.code, **error.params})
