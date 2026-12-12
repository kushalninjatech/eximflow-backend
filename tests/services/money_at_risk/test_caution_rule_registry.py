"""#1071: `RULES` held `PROCEEDS_CAUTION_RISK` twice (a keep-both merge leftover), so the later
entry, #998's `collect`, won and #1058's per-currency lines never ran. Through
`MoneyAtRiskService.list`, a caution bill open in USD and EUR gives two lines, each keyed
`money_key(...) + ":<currency>"`. Hermetic: the countdown rows, tenant, rates and stored rows are
faked; the service, `collect` and the registry are the real ones. Synthetic data; IN pack."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.access_policy import AccessPolicy
from app.core.alert_constants import AlertKind
from app.core.constants import ActorType
from app.core.money_at_risk_constants import MoneyAtRiskKind, money_key
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.tenant import Tenant
from app.schemas.export_proceeds import ExportProceedsRow
from app.services.money_at_risk import service as service_mod
from app.services.money_at_risk.service import RULES, MoneyAtRiskService
from tests.services.money_at_risk.test_caution_all_currencies import TODAY, amount, bill
from tests.services.money_at_risk.test_money_at_risk_caution import _FakeAIRows

CAUTION = MoneyAtRiskKind.PROCEEDS_CAUTION_RISK


class _StoredRows:
    async def first_seen(self, keys: object) -> dict[str, date]:
        return {}

    async def recovered(self, since: date, kinds: object) -> list[object]:
        return []


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[ExportProceedsRow]:
    """The countdown rows the caution source reads, and the request's tenant, without a database."""
    found: list[ExportProceedsRow] = []

    async def all_open_rows(self: object) -> list[ExportProceedsRow]:
        return list(found)

    tenant = Tenant(
        id=uuid.uuid4(),
        name="Synthetic",
        country="IN",
        base_currency="INR",
        fiscal_year_start_month=4,
    )

    async def get(self: object, tenant_id: uuid.UUID) -> Tenant:
        return tenant

    async def no_rates(*args: object) -> dict[str, object]:
        return {}

    from app.services.alerts.sources import proceeds_caution

    monkeypatch.setattr(proceeds_caution.ExportProceedsService, "all_open_rows", all_open_rows)
    monkeypatch.setattr(service_mod.TenantRepository, "get", get)
    monkeypatch.setattr(service_mod, "listed_rates", no_rates)
    monkeypatch.setattr(service_mod, "tenant_today", lambda t: TODAY)
    monkeypatch.setattr(service_mod, "entity_scope", lambda s: None)
    return found


def _service() -> MoneyAtRiskService:
    service = MoneyAtRiskService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM),
        cast(Any, SimpleNamespace(sync_session=object())),
        cast(Any, None),
        permissions={Permission.FINANCE_READ},
        policy=AccessPolicy.build(Permission),
        user_id=None,
    )
    service._ai_rows = cast(Any, _FakeAIRows())
    service._items = cast(Any, _StoredRows())
    return service


def test_ac1_two_currency_caution_bill_gives_two_lines(rows: list[ExportProceedsRow]) -> None:
    sb = bill(amount("USD", "5000"), amount("EUR", "2000"))
    rows.append(sb)
    built = asyncio.run(_service().list([CAUTION]))

    base = money_key(CAUTION, "customs_declaration", sb.declaration_id)
    lines = sorted(built.items, key=lambda i: i.currency)
    assert [(i.kind, i.key, i.currency, i.amount) for i in lines] == [
        (CAUTION, f"{base}:EUR", "EUR", Decimal("2000")),
        (CAUTION, f"{base}:USD", "USD", Decimal("5000")),
    ]
    assert {i.subject.id for i in lines} == {sb.declaration_id}
    (total,) = (k for k in built.kinds if k.kind is CAUTION)
    assert total.count == 2
    assert [(a.currency, a.amount) for a in total.total.amounts] == [
        ("EUR", Decimal("2000")),
        ("USD", Decimal("5000")),
    ]


def test_caution_rule_is_the_per_currency_one() -> None:
    feed_kind, rule = RULES[CAUTION]
    assert feed_kind is AlertKind.PROCEEDS_CAUTION_RISK
    assert getattr(rule, "__name__", None) == "money_lines"
