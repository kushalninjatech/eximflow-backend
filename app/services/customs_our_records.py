"""Our side of a customs comparison (ADR 0720): the values our records hold for the field keys the
rules name, built the same way for the broker's checklist (#647) and the filed shipping bill
(#648). Extracted unchanged from #647's checklist service.

Our records are the ones the consistency view uses (ADR 0125): the shipment's master data as
documents print it, the first invoice and packing list, plus the company's live registrations,
its default bank account, the live export declaration and the shipment's incentive claims. Only
the values the rules name are exposed (no costs).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from app.core import clock, copy
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.exceptions import NotFoundError
from app.core.payment_constants import IncentiveStatus
from app.core.tenancy import TenantContext
from app.repositories.compose import ComposeRepositories
from app.repositories.customs import CustomsDeclarationRepository, ShipmentFacts
from app.repositories.payments import IncentiveRepository
from app.rules.checks import normalize as n
from app.rules.customs_checklist import FieldRule, Line, Value
from app.services.compose.context import MasterSnapshot
from app.services.compose.loader import SnapshotLoader
from app.services.consistency_service import ConsistencyService

# The bank's code with customs also stands on the company's bank account (ADR 0078).
_BANK_CODE_KEY = "shipper.bank_code"


class OurRecords:
    def __init__(
        self,
        ctx: TenantContext,
        compose: ComposeRepositories,
        consistency: ConsistencyService,
        declarations: CustomsDeclarationRepository,
        incentives: IncentiveRepository,
    ) -> None:
        self._ctx = ctx
        self._compose = compose
        self._consistency = consistency
        self._declarations = declarations
        self._incentives = incentives

    async def values(
        self, shipment: ShipmentFacts, rules: Sequence[FieldRule], country: str | None
    ) -> tuple[dict[str, Value], list[Line]]:
        record = await self._compose.shipments.shipments.get_live(shipment.id)
        if record is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        master = await SnapshotLoader(self._compose, self._ctx.tenant_id).matrix_master(record)
        matrix = (await self._consistency.matrix(shipment.id)).fields

        def cell(key: str, *sources: str) -> Value | None:
            for source in sources:
                sv = matrix.get(key, {}).get(source)
                if sv is not None and not sv.is_empty and sv.value is not None:
                    return Value(sv.value, source=source)
            return None

        ours: dict[str, Value | None] = {
            "invoice.number": cell("invoice.number", "CI"),
            "invoice.date": cell("invoice.date", "CI"),
            "invoice.currency": cell("invoice.currency", "MASTER"),
            "invoice.amount": cell("invoice.amount", "MASTER"),
            "incoterm": _snap(master.incoterm if master else None) or cell("incoterm", "MASTER"),
            "buyer.name": _snap(master.buyer.name if master else None),
            "transport.pol": cell("transport.pol", "MASTER"),
            "transport.pod": cell("transport.pod", "MASTER"),
            "goods.destination_country": _snap(
                (master.destination_country if master else None) or record.destination_country
            ),
            "goods.hs_code": cell("goods.hs_code", "MASTER"),
            "goods.packages_count": cell("goods.packages_count", "MASTER"),
            "goods.net_weight_kg": cell("goods.net_weight_kg", "MASTER", "PL"),
            "goods.gross_weight_kg": cell("goods.gross_weight_kg", "MASTER", "PL"),
            "goods.marks": _marks(master) or cell("goods.marks", "PL"),
        }
        rate = await self._exchange_rate(shipment)
        if rate is not None:
            ours["customs.exchange_rate"] = Value(rate, source="declaration")
        incoterm = ours["incoterm"]
        if incoterm is not None and n.alnum_upper(str(incoterm.value)) == "FOB":
            amount = ours["invoice.amount"]
            ours["customs.value"] = Value(amount.value, source="MASTER") if amount else None
        currency = ours["invoice.currency"]
        ours.update(
            await self._pack_values(
                shipment, rules, country, str(currency.value) if currency else None
            )
        )
        return {k: v for k, v in ours.items() if v is not None}, _our_lines(master)

    async def _exchange_rate(self, shipment: ShipmentFacts) -> Decimal | None:
        """The live export declaration's rate (draft or filed, not cancelled): the latest one."""
        live = [
            d
            for d in await self._declarations.for_shipment(shipment.id)
            if d.trade_direction == "export"
            and d.status != CustomsDeclarationStatus.CANCELLED.value
        ]
        return live[-1].exchange_rate if live else None

    async def _pack_values(
        self,
        shipment: ShipmentFacts,
        rules: Sequence[FieldRule],
        country: str | None,
        currency: str | None,
    ) -> dict[str, Value | None]:
        """Values the pack's rules name by source: `registration:<type>`, `incentive:<programme>`
        and `rule` (always expected)."""
        out: dict[str, Value | None] = {}
        registrations: dict[str, list[str]] | None = None
        claims: set[str] | None = None
        for rule in rules:
            kind, _, code = rule.source.partition(":")
            if kind == "registration" and country:
                if registrations is None:
                    registrations = defaultdict(list)
                    for reg in await self._compose.registrations.live_on(
                        country, clock.now().date(), entity_id=shipment.entity_id
                    ):
                        registrations[reg.type_code.upper()].append(reg.number)
                numbers = list(registrations.get(code, []))
                if rule.key == _BANK_CODE_KEY and currency:
                    account = await self._compose.bank_accounts.default_for(
                        currency, entity_id=shipment.entity_id
                    )
                    if account is not None and account.ad_code:
                        numbers.append(account.ad_code)
                out[rule.key] = _registration_value(rule, code, numbers)
            elif kind == "incentive":
                if claims is None:
                    claims = {
                        c.programme_code.upper()
                        for c in await self._incentives.for_shipment(shipment.id)
                        if c.status != IncentiveStatus.REJECTED.value
                    }
                out[rule.key] = Value(True, source=rule.source) if code in claims else None
            elif kind == "rule":
                out[rule.key] = Value(True, source=rule.source)
        return out


def _snap(value: str | None) -> Value | None:
    return Value(value, source="MASTER") if value else None


def _marks(master: MasterSnapshot | None) -> Value | None:
    if master is None:
        return None
    marks = list(
        dict.fromkeys(ln.marks.strip() for ln in master.lines if ln.marks and ln.marks.strip())
    )
    return Value("\n".join(marks), source="MASTER") if marks else None


def _our_lines(master: MasterSnapshot | None) -> list[Line]:
    if master is None:
        return []
    return [
        Line(
            ref=f"line:{ln.line_no}",
            hs=ln.hs_code,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            amount=ln.amount,
            source="MASTER",
        )
        for ln in master.lines
    ]


def _registration_value(rule: FieldRule, code: str, numbers: list[str]) -> Value | None:
    numbers = [x for x in dict.fromkeys(numbers) if x]
    if not numbers:
        return None
    source = rule.source
    if rule.comparator == "text_contains":
        # The registration being live is the fact compared (IN: an LUT for zero-rated exports).
        return Value(code, source=source)
    if rule.comparator in ("one_of", "one_of_digits"):
        return Value(numbers, source=source)
    return Value(numbers[0], source=source)
