"""Billing data model (ADR 0435) on the real database: workspace subscriptions are isolated per
tenant (FORCE RLS), the catalogue is read-only for the app role, entitlement keys and values are
CHECKed, prices are effective-dated, and the placeholder catalogue is seeded."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_usage import Meter
from app.core.billing_constants import (
    BillingEntitlementKey,
    BillingProviderKey,
    PlanInterval,
    SubscriptionStatus,
    is_feature,
    meter_entitlement,
)
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.billing import (
    BillingPlan,
    BillingPlanEntitlement,
    BillingPlanPrice,
    WorkspaceSubscription,
)
from app.repositories.billing import BillingPlanRepository, WorkspaceSubscriptionRepository
from app.schemas.billing import EntitlementRead, PlanPriceRead, PlanRead, SubscriptionRead
from tests.integration.conftest import Workspace, WorkspaceFactory

TODAY = date(2026, 12, 3)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def _subscription(ws: Workspace, **values: Any) -> WorkspaceSubscription:
    fields: dict[str, Any] = {
        "tenant_id": ws.tenant_id,
        "plan_code": "growth",
        "currency": "USD",
        "status": SubscriptionStatus.TRIALING.value,
        "trial_ends_at": datetime(2026, 12, 17, tzinfo=UTC),
        "billing_email": "billing@example.test",
    }
    fields.update(values)
    return WorkspaceSubscription(**fields)


async def subscribe(ws: Workspace, **values: Any) -> WorkspaceSubscription:
    """As the lifecycle would: system code inside the tenant's transaction."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return await WorkspaceSubscriptionRepository(s).add(_subscription(ws, **values))


async def mine(ws: Workspace) -> WorkspaceSubscription | None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return await WorkspaceSubscriptionRepository(s).get_mine()


@pytest.fixture
async def test_plan(owner_sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    """A private plan written as the owner (as the ops script would), removed afterwards."""
    code = f"test_{uuid.uuid4().hex[:10]}"
    async with owner_sessions() as s, s.begin():
        s.add(BillingPlan(code=code, name="Test plan", interval="month", is_public=False))
    yield code
    async with owner_sessions() as s, s.begin():
        await s.execute(delete(BillingPlanPrice).where(BillingPlanPrice.plan_code == code))
        await s.execute(
            delete(BillingPlanEntitlement).where(BillingPlanEntitlement.plan_code == code)
        )
        await s.execute(delete(BillingPlan).where(BillingPlan.code == code))


async def owner_exec(
    owner_sessions: async_sessionmaker[AsyncSession], statement: str, **params: Any
) -> None:
    async with owner_sessions() as s, s.begin():
        await s.execute(text(statement), params)


# ------------------------------------------------------------------------------- AC2: tenant RLS


async def test_ac2_subscription_rls_isolated(ws: Workspace, other_ws: Workspace) -> None:
    ours = await subscribe(ws, provider_subscription_id=f"sub_{uuid.uuid4().hex}")
    assert ours.provider_subscription_id is not None

    # Tenant B reads nothing of tenant A's, by any path.
    assert await mine(other_ws) is None
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        repo = WorkspaceSubscriptionRepository(s)
        assert await repo.get(ours.id) is None
        assert await repo.get_mine(lock=True) is None
        assert (
            await repo.by_provider_subscription(
                BillingProviderKey.FAKE, ours.provider_subscription_id
            )
            is None
        )
        assert await s.scalar(select(func.count()).select_from(WorkspaceSubscription)) == 0

    # Tenant B cannot update or delete tenant A's row: RLS makes it invisible (0 rows).
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        updated = await s.execute(
            update(WorkspaceSubscription)
            .where(WorkspaceSubscription.id == ours.id)
            .values(extra_seats=99, status="cancelled")
        )
        deleted = await s.execute(
            delete(WorkspaceSubscription).where(WorkspaceSubscription.id == ours.id)
        )
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        assert deleted.rowcount == 0  # type: ignore[attr-defined]

    row = await mine(ws)
    assert row is not None
    assert (row.id, row.extra_seats, row.status) == (ours.id, 0, "trialing")


async def test_ac2_writing_a_row_for_another_workspace_is_refused(
    ws: Workspace, other_ws: Workspace
) -> None:
    async def write() -> None:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            s.add(_subscription(other_ws))
            await s.flush()

    with pytest.raises(DBAPIError, match="row-level security"):
        await write()
    assert await mine(other_ws) is None


async def test_app_role_sees_no_subscription_without_a_tenant(
    ws: Workspace, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    await subscribe(ws)
    async with app_sessions() as s, s.begin():
        assert await s.scalar(select(func.count()).select_from(WorkspaceSubscription)) == 0


# ----------------------------------------------------------------------- subscription repository


async def test_get_mine_returns_the_workspaces_row_and_locks_it(ws: Workspace) -> None:
    assert await mine(ws) is None
    created = await subscribe(ws, current_period_start=datetime(2026, 12, 1, tzinfo=UTC))
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await WorkspaceSubscriptionRepository(s).get_mine(lock=True)
        assert row is not None
        assert row.id == created.id
        # Defaults from the contract.
        assert row.provider == BillingProviderKey.FAKE.value
        assert row.cancel_at_period_end is False
        assert row.extra_seats == 0
        assert row.version == 1
        assert row.tax_registration_id is None


async def test_by_provider_subscription_finds_the_row_in_its_own_tenant(ws: Workspace) -> None:
    ref = f"sub_{uuid.uuid4().hex}"
    created = await subscribe(
        ws, provider=BillingProviderKey.PADDLE.value, provider_subscription_id=ref
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        repo = WorkspaceSubscriptionRepository(s)
        found = await repo.by_provider_subscription(BillingProviderKey.PADDLE, ref)
        assert found is not None
        assert found.id == created.id
        # The provider is part of the key.
        assert await repo.by_provider_subscription(BillingProviderKey.STRIPE, ref) is None


async def test_tenant_for_provider_subscription_resolves_without_a_tenant(
    ws: Workspace, other_ws: Workspace, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    """A provider webhook has no tenant: the SECURITY DEFINER lookup returns the owning workspace's
    id (and nothing else), which the caller then uses to open that tenant's transaction."""
    ref = f"sub_{uuid.uuid4().hex}"
    other_ref = f"sub_{uuid.uuid4().hex}"
    created = await subscribe(
        ws, provider=BillingProviderKey.STRIPE.value, provider_subscription_id=ref
    )
    await subscribe(
        other_ws, provider=BillingProviderKey.STRIPE.value, provider_subscription_id=other_ref
    )

    async with system_session(app_sessions) as s:
        repo = WorkspaceSubscriptionRepository(s)
        # The row itself stays invisible without a tenant ...
        assert await repo.by_provider_subscription(BillingProviderKey.STRIPE, ref) is None
        # ... but the lookup finds whose it is.
        assert (
            await repo.tenant_for_provider_subscription(BillingProviderKey.STRIPE, ref)
            == ws.tenant_id
        )
        assert (
            await repo.tenant_for_provider_subscription(BillingProviderKey.STRIPE, other_ref)
            == other_ws.tenant_id
        )
        # The provider is part of the key; unknown references resolve to nothing.
        assert await repo.tenant_for_provider_subscription(BillingProviderKey.PADDLE, ref) is None
        assert (
            await repo.tenant_for_provider_subscription(BillingProviderKey.STRIPE, "sub_unknown")
            is None
        )

    async with system_session(app_sessions) as s:
        tenant_id = await WorkspaceSubscriptionRepository(s).tenant_for_provider_subscription(
            BillingProviderKey.STRIPE, ref
        )
    assert tenant_id == ws.tenant_id
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        found = await WorkspaceSubscriptionRepository(s).by_provider_subscription(
            BillingProviderKey.STRIPE, ref
        )
        assert found is not None
        assert found.id == created.id


async def test_one_subscription_per_workspace(ws: Workspace) -> None:
    await subscribe(ws)
    with pytest.raises(DBAPIError, match="uq_workspace_subscriptions_tenant_id"):
        await subscribe(ws, status=SubscriptionStatus.CANCELLED.value)


async def test_provider_subscription_id_is_unique_per_provider(
    ws: Workspace, other_ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    ref = f"sub_{uuid.uuid4().hex}"
    await subscribe(ws, provider="stripe", provider_subscription_id=ref)
    # Another provider may reuse the reference; the same provider may not (across tenants too).
    await subscribe(other_ws, provider="razorpay", provider_subscription_id=ref)
    third = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    with pytest.raises(DBAPIError, match="uq_workspace_subscriptions_provider_subscription"):
        await subscribe(third, provider="stripe", provider_subscription_id=ref)


async def test_many_subscriptions_may_have_no_provider_reference(
    ws: Workspace, other_ws: Workspace
) -> None:
    await subscribe(ws)
    await subscribe(other_ws)
    assert (await mine(ws)) is not None
    assert (await mine(other_ws)) is not None


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"status": "paused"}, "ck_workspace_subscriptions_status_valid"),
        ({"provider": "paypal"}, "ck_workspace_subscriptions_provider_valid"),
        ({"currency": "usd"}, "ck_workspace_subscriptions_currency_format"),
        ({"extra_seats": -1}, "ck_workspace_subscriptions_extra_seats_not_negative"),
        (
            {
                "current_period_start": datetime(2026, 12, 2, tzinfo=UTC),
                "current_period_end": datetime(2026, 12, 1, tzinfo=UTC),
            },
            "ck_workspace_subscriptions_period_order",
        ),
        ({"plan_code": "platinum"}, "fk_workspace_subscriptions_plan_code_billing_plans"),
        (
            {"tax_registration_id": uuid.UUID(int=1)},
            "fk_workspace_subscriptions_tax_registration_id_company__c93c",
        ),
    ],
)
async def test_subscription_constraints(
    ws: Workspace, values: dict[str, Any], constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=constraint):
        await subscribe(ws, **values)


async def test_subscription_read_hides_provider_references(ws: Workspace) -> None:
    row = await subscribe(
        ws, provider="stripe", provider_customer_id="cus_x", provider_subscription_id="sub_x1"
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        fresh = await WorkspaceSubscriptionRepository(s).get_mine()
        assert fresh is not None
        read = SubscriptionRead.model_validate(fresh)
    body = read.model_dump(mode="json")
    assert body["id"] == str(row.id)
    assert body["status"] == "trialing"
    assert body["provider"] == "stripe"
    assert "provider_customer_id" not in body
    assert "provider_subscription_id" not in body


# ------------------------------------------------------------- AC3: catalogue read-only for app

REFERENCE_WRITES = {
    "billing_plans": (
        "INSERT INTO billing_plans (code, name, interval) VALUES ('hacked', 'Hacked', 'month')",
        "UPDATE billing_plans SET name = 'Free' WHERE code = 'growth'",
        "DELETE FROM billing_plans WHERE code = 'growth'",
    ),
    "billing_plan_prices": (
        "INSERT INTO billing_plan_prices (id, plan_code, currency, amount, effective_from)"
        " VALUES (gen_random_uuid(), 'growth', 'USD', 0, '2026-12-02')",
        "UPDATE billing_plan_prices SET amount = 0",
        "DELETE FROM billing_plan_prices",
    ),
    "billing_plan_entitlements": (
        "INSERT INTO billing_plan_entitlements (plan_code, key, int_value)"
        " VALUES ('growth', 'meter:ai_drafts', NULL)",
        "UPDATE billing_plan_entitlements SET int_value = NULL",
        "DELETE FROM billing_plan_entitlements",
    ),
}


@pytest.mark.parametrize(
    "statement",
    [s for statements in REFERENCE_WRITES.values() for s in statements],
)
async def test_ac3_reference_tables_read_only_for_app(ws: Workspace, statement: str) -> None:
    # Even inside a tenant transaction with a system actor, the app role cannot write them.
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            await s.execute(text(statement))


@pytest.mark.parametrize("table", list(REFERENCE_WRITES))
async def test_ac3_app_role_can_read_the_catalogue(
    app_sessions: async_sessionmaker[AsyncSession], table: str
) -> None:
    async with app_sessions() as s, s.begin():
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0
        for privilege in ("INSERT", "UPDATE", "DELETE"):
            allowed = await s.scalar(
                text("SELECT has_table_privilege('eximflow_app', :t, :p)"),
                {"t": table, "p": privilege},
            )
            assert allowed is False, (table, privilege)


# ------------------------------------------------------------------ AC4: entitlement key CHECK


@pytest.mark.parametrize("key", ["meter:coffee_cups", "feature:teleport", "seats", "METER:ai"])
async def test_ac4_unknown_key_rejected(
    owner_sessions: async_sessionmaker[AsyncSession], test_plan: str, key: str
) -> None:
    with pytest.raises(DBAPIError, match="ck_billing_plan_entitlements_key_valid"):
        await owner_exec(
            owner_sessions,
            "INSERT INTO billing_plan_entitlements (plan_code, key, int_value) VALUES (:p, :k, 1)",
            p=test_plan,
            k=key,
        )


async def test_ac4_every_known_key_is_accepted(
    owner_sessions: async_sessionmaker[AsyncSession], test_plan: str
) -> None:
    async with owner_sessions() as s, s.begin():
        for key in BillingEntitlementKey:
            s.add(
                BillingPlanEntitlement(
                    plan_code=test_plan,
                    key=key.value,
                    int_value=None if is_feature(key) else Decimal(5),
                    bool_value=True if is_feature(key) else None,
                )
            )
    async with owner_sessions() as s:
        entitlements = await BillingPlanRepository(s).entitlements(test_plan)
    assert {e.key for e in entitlements} == {k.value for k in BillingEntitlementKey}


@pytest.mark.parametrize(
    ("int_value", "bool_value", "constraint"),
    [
        (Decimal(-1), None, "ck_billing_plan_entitlements_int_value_not_negative"),
        (None, True, "ck_billing_plan_entitlements_value_shape"),
        (Decimal(3), False, "ck_billing_plan_entitlements_value_shape"),
    ],
)
async def test_entitlement_values_match_their_key(
    owner_sessions: async_sessionmaker[AsyncSession],
    test_plan: str,
    int_value: Decimal | None,
    bool_value: bool | None,
    constraint: str,
) -> None:
    with pytest.raises(DBAPIError, match=constraint):
        async with owner_sessions() as s, s.begin():
            s.add(
                BillingPlanEntitlement(
                    plan_code=test_plan,
                    key=BillingEntitlementKey.SEATS_INCLUDED.value,
                    int_value=int_value,
                    bool_value=bool_value,
                )
            )


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "INSERT INTO billing_plans (code, name, interval) VALUES ('Bad-Code', 'x', 'month')",
            "ck_billing_plans_code_format",
        ),
        (
            "INSERT INTO billing_plans (code, name, interval) VALUES ('weekly_x', 'x', 'week')",
            "ck_billing_plans_interval_valid",
        ),
        (
            "INSERT INTO billing_plans (code, name, interval, trial_days)"
            " VALUES ('neg_trial', 'x', 'month', -1)",
            "ck_billing_plans_trial_days_not_negative",
        ),
        (
            "INSERT INTO billing_plan_prices (id, plan_code, currency, amount, effective_from)"
            " VALUES (gen_random_uuid(), 'growth', 'usd', 1, '2030-01-01')",
            "ck_billing_plan_prices_currency_format",
        ),
        (
            "INSERT INTO billing_plan_prices (id, plan_code, currency, amount, effective_from)"
            " VALUES (gen_random_uuid(), 'growth', 'EUR', -1, '2030-01-01')",
            "ck_billing_plan_prices_amount_not_negative",
        ),
        (
            "INSERT INTO billing_plan_prices"
            " (id, plan_code, currency, amount, extra_seat_amount, effective_from)"
            " VALUES (gen_random_uuid(), 'growth', 'EUR', 1, -1, '2030-01-01')",
            "ck_billing_plan_prices_extra_seat_amount_not_negative",
        ),
        (
            "INSERT INTO billing_plan_prices (id, plan_code, currency, amount, effective_from)"
            " VALUES (gen_random_uuid(), 'growth', 'USD', 1, '2026-12-01')",
            "uq_billing_plan_prices_plan_code",
        ),
        (
            "INSERT INTO billing_plan_prices (id, plan_code, currency, amount, effective_from)"
            " VALUES (gen_random_uuid(), 'nope', 'USD', 1, '2030-01-01')",
            "fk_billing_plan_prices_plan_code_billing_plans",
        ),
    ],
)
async def test_catalogue_constraints(
    owner_sessions: async_sessionmaker[AsyncSession], statement: str, constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=constraint):
        await owner_exec(owner_sessions, statement)


# -------------------------------------------------------------------- AC5: effective-dated price


async def test_ac5_price_effective_dating(
    owner_sessions: async_sessionmaker[AsyncSession], test_plan: str, ws: Workspace
) -> None:
    async with owner_sessions() as s, s.begin():
        for effective, amount in (
            (date(2026, 1, 1), "100.0000"),
            (date(2026, 6, 1), "120.0000"),
            (date(2027, 1, 1), "150.5000"),
        ):
            s.add(
                BillingPlanPrice(
                    plan_code=test_plan,
                    currency="USD",
                    amount=Decimal(amount),
                    effective_from=effective,
                )
            )
        s.add(
            BillingPlanPrice(
                plan_code=test_plan,
                currency="INR",
                amount=Decimal("9000"),
                effective_from=date(2026, 3, 1),
            )
        )

    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        plans = BillingPlanRepository(s)

        async def amount(currency: str, on: date) -> Decimal | None:
            row = await plans.price(test_plan, currency, on)
            return None if row is None else row.amount

        assert await amount("USD", date(2025, 12, 31)) is None  # before the first price
        assert await amount("USD", date(2026, 1, 1)) == Decimal("100")  # on the day it starts
        assert await amount("USD", date(2026, 5, 31)) == Decimal("100")
        assert await amount("USD", date(2026, 6, 1)) == Decimal("120")
        assert await amount("USD", date(2026, 12, 31)) == Decimal("120")
        assert await amount("USD", date(2030, 1, 1)) == Decimal("150.5")
        assert await amount("usd", date(2030, 1, 1)) == Decimal("150.5")
        # Per currency: INR has its own dates; EUR has no price at all.
        assert await amount("INR", date(2026, 2, 28)) is None
        assert await amount("INR", date(2026, 3, 1)) == Decimal("9000")
        assert await amount("EUR", date(2030, 1, 1)) is None
        # No price for an unknown plan.
        assert await plans.price("no_such_plan", "USD", TODAY) is None


async def test_ac5_seeded_price_lookups(ws: Workspace) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        plans = BillingPlanRepository(s)
        usd = await plans.price("growth", "USD", TODAY)
        assert usd is not None
        assert PlanPriceRead.model_validate(usd).model_dump(mode="json") | {"id": None} == {
            "id": None,
            "plan_code": "growth",
            "currency": "USD",
            "amount": "499.0000",
            "extra_seat_amount": "25.0000",
            "effective_from": "2026-12-01",
        }
        assert await plans.price("growth", "EUR", TODAY) is None  # no EUR price yet
        assert await plans.price("growth", "USD", date(2026, 11, 30)) is None


# ------------------------------------------------------------------- AC6: placeholder catalogue

SEATS = {"starter": 3, "growth": 10, "scale": 30}
PRICES = {
    ("starter", "USD"): ("199.0000", "25.0000"),
    ("starter", "INR"): ("16999.0000", "1999.0000"),
    ("growth", "USD"): ("499.0000", "25.0000"),
    ("growth", "INR"): ("41999.0000", "1999.0000"),
    ("scale", "USD"): ("1499.0000", "20.0000"),
    ("scale", "INR"): ("124999.0000", "1499.0000"),
}


async def test_ac6_seeded_placeholder_plans(ws: Workspace, test_plan: str) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        plans = BillingPlanRepository(s)
        public = await plans.public()
        # The private test plan is not offered; the three seeded plans are, in display order.
        assert test_plan not in {p.code for p in public}
        assert [p.code for p in public][:3] == ["starter", "growth", "scale"]

        growth = await plans.get("growth")
        assert growth is not None
        assert PlanRead.model_validate(growth).model_dump(mode="json") == {
            "code": "growth",
            "name": "Growth",
            "description": None,
            "interval": "month",
            "trial_days": 14,
            "is_public": True,
            "sort_order": 20,
            "archived_at": None,
        }
        assert await plans.get("platinum") is None

        for code in ("starter", "growth", "scale"):
            plan = await plans.get(code)
            assert plan is not None
            assert plan.interval == PlanInterval.MONTH.value
            for currency in ("USD", "INR"):
                price = await plans.price(code, currency, TODAY)
                assert price is not None
                read = PlanPriceRead.model_validate(price).model_dump(mode="json")
                assert (read["amount"], read["extra_seat_amount"]) == PRICES[(code, currency)]
                assert read["effective_from"] == "2026-12-01"

            entitlements = {e.key: e for e in await plans.entitlements(code)}
            # Seats + all nine meters, no feature flags.
            assert set(entitlements) == {
                k.value for k in BillingEntitlementKey if not is_feature(k)
            } - {"monthly_credit_grant"}  # #707: the Early access plan's key (migration 0705)
            assert len(entitlements) == 10
            assert all(e.bool_value is None for e in entitlements.values())
            seats = entitlements[BillingEntitlementKey.SEATS_INCLUDED.value]
            assert seats.int_value == SEATS[code]

        growth_pages = await _entitlement(plans, "growth", Meter.DOCUMENT_PAGES_READ)
        assert growth_pages.model_dump(mode="json") == {
            "plan_code": "growth",
            "key": "meter:document_pages_read",
            "int_value": "5000.0000",
            "bool_value": None,
        }
        # Scale: unlimited on every meter.
        for meter in Meter:
            assert (await _entitlement(plans, "scale", meter)).int_value is None


async def _entitlement(plans: BillingPlanRepository, code: str, meter: Meter) -> EntitlementRead:
    key = meter_entitlement(meter).value
    rows = [e for e in await plans.entitlements(code) if e.key == key]
    assert len(rows) == 1
    return EntitlementRead.model_validate(rows[0])


async def test_archived_plans_are_not_offered(
    owner_sessions: async_sessionmaker[AsyncSession], test_plan: str, ws: Workspace
) -> None:
    async with owner_sessions() as s, s.begin():
        await s.execute(
            update(BillingPlan)
            .where(BillingPlan.code == test_plan)
            .values(is_public=True, archived_at=datetime(2026, 12, 1, tzinfo=UTC))
        )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        plans = BillingPlanRepository(s)
        assert test_plan not in {p.code for p in await plans.public()}
        archived = await plans.get(test_plan)
        assert archived is not None
        assert archived.archived_at is not None
