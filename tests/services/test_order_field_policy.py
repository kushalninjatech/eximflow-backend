"""Order reads and writes under a field policy (ADR 0145): each class (cost, margin, supplier) is
redacted on its own, per resource, and nobody enters or erases what they can't see."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.access_policy import AccessPolicy, FieldClass, HiddenField, SensitiveResource
from app.core.constants import ActorType, Role
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.models.orders import PurchaseOrder, QuotationLine
from app.schemas.orders import QuotationLineRead
from app.services.numbering_service import NumberingService
from app.services.order_support import OrderBase, OrderRepositories, legacy_policy
from tests.services.test_order_support import CUSTOMER_A, FakeLookups, quotation

D = Decimal
SUPPLIER = uuid.uuid4()
SALES = permissions_for(Role.SALES)


def service(policy: AccessPolicy) -> OrderBase:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    repos = cast(OrderRepositories, SimpleNamespace(lookups=FakeLookups()))
    return OrderBase(ctx, repos, cast(NumberingService, None), costs_visible=True, policy=policy)


def hiding(*rules: HiddenField) -> AccessPolicy:
    return AccessPolicy.build(SALES, rules)


def _quotation() -> Any:
    return quotation(
        id=uuid.uuid4(),
        ref="QT-26-002",
        revision=1,
        status="draft",
        trade_direction="export",
        incoterm_place=None,
        payment_terms=None,
        notes=None,
        pricing_status="complete",
        pricing_missing=[],
        subtotal_amount=D("1"),
        discount_total=D("0"),
        goods_amount=D("1"),
        insurance_total=D("0"),
        total_amount=D("1"),
        cost_total=D("0.5"),
        margin_amount=D("0.5"),
        margin_pct=D("50"),
        version=1,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        requirement_id=None,
        customer_id=CUSTOMER_A,
        valid_until=None,
        supersedes_id=None,
        sent_at=None,
        decided_at=None,
        decision_reason=None,
    )


def _line() -> QuotationLineRead:
    return QuotationLineRead.model_construct(
        id=uuid.uuid4(),
        line_no=1,
        description="Acetone",
        quantity=D("1"),
        unit="KGM",
        unit_price=D("1"),
        unit_cost=D("0.5"),
        cost_source="manual",
        cost_source_ref="PO-1",
        supplier_id=SUPPLIER,
    )


@pytest.mark.parametrize(
    ("rules", "cost", "margin", "supplier"),
    [
        ((), True, True, True),
        ((HiddenField(FieldClass.COST),), False, True, True),
        ((HiddenField(FieldClass.MARGIN),), True, False, True),
        ((HiddenField(FieldClass.SUPPLIER),), True, True, False),
        ((HiddenField(FieldClass.MARGIN, SensitiveResource.SALES_ORDER),), True, True, True),
        (
            (
                HiddenField(FieldClass.COST),
                HiddenField(FieldClass.MARGIN),
                HiddenField(FieldClass.SUPPLIER),
            ),
            False,
            False,
            False,
        ),
    ],
)
def test_each_class_is_hidden_on_its_own(
    rules: tuple[HiddenField, ...], cost: bool, margin: bool, supplier: bool
) -> None:
    svc = service(hiding(*rules))
    head = svc.quotation_read(_quotation(), {})
    assert (head.cost_total is not None) is cost
    assert (head.margin_amount is not None, head.margin_pct is not None) == (margin, margin)
    assert head.costs_visible is cost
    hidden = {FieldClass(c) for c in head.hidden_fields}
    assert (FieldClass.COST in hidden, FieldClass.MARGIN in hidden) == (not cost, not margin)
    assert head.total_amount == D("1")  # prices to customers are always shown
    line = svc._redact_line(_line(), SensitiveResource.QUOTATION)
    assert (line.unit_cost is not None, line.cost_source_ref is not None) == (cost, cost)
    assert (line.supplier_id is not None) is supplier
    assert line.unit_price == D("1")


def test_fixed_role_redaction_is_unchanged() -> None:
    viewer = service(AccessPolicy.for_role(Role.VIEWER))
    legacy = service(legacy_policy(False))
    a, b = viewer.quotation_read(_quotation(), {}), legacy.quotation_read(_quotation(), {})
    assert (a.cost_total, a.margin_pct, a.costs_visible) == (b.cost_total, b.margin_pct, False)


def _po(**kw: Any) -> PurchaseOrder:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "ref": "PO-26-001",
        "status": "draft",
        "trade_direction": "export",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": None,
        "payment_terms": None,
        "notes": None,
        "freight_amount": D("10"),
        "insurance_amount": None,
        "insurance_rate_pct": None,
        "insurance_cover_pct": D("110"),
        "discount_pct": None,
        "discount_amount": None,
        "pricing_status": "complete",
        "pricing_missing": [],
        "subtotal_amount": D("100"),
        "discount_total": D("0"),
        "goods_amount": D("100"),
        "insurance_total": D("0"),
        "total_amount": D("110"),
        "version": 1,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 12, 1, tzinfo=UTC),
        "supplier_id": SUPPLIER,
        "sales_order_id": None,
        "order_date": datetime(2026, 12, 1, tzinfo=UTC).date(),
        "cargo_ready_date": None,
        "status_reason": None,
    }
    values.update(kw)
    return PurchaseOrder(**values)


def test_purchase_orders_hide_amounts_and_suppliers_separately() -> None:
    names = {SUPPLIER: "Gujarat Solvents Synthetic"}
    cost_blind = service(hiding(HiddenField(FieldClass.COST, SensitiveResource.PURCHASE_ORDER)))
    read = cost_blind.purchase_order_read(_po(), names)
    assert read.total_amount is None
    assert read.freight_amount is None
    assert read.supplier_name == "Gujarat Solvents Synthetic"
    supplier_blind = service(hiding(HiddenField(FieldClass.SUPPLIER)))
    read = supplier_blind.purchase_order_read(_po(), names)
    assert read.total_amount == D("110")
    assert (read.supplier_id, read.supplier_name) == (None, None)


def test_writes_refuse_costs_and_suppliers_the_caller_cant_see() -> None:
    blind = service(hiding(HiddenField(FieldClass.COST)))
    with pytest.raises(PermissionDeniedError):
        blind._ensure_may_write_costs(
            SensitiveResource.QUOTATION, [SimpleNamespace(unit_cost=D("1"), supplier_id=None)]
        )
    blind._ensure_may_write_costs(
        SensitiveResource.QUOTATION, [SimpleNamespace(unit_cost=None, supplier_id=SUPPLIER)]
    )
    no_supplier = service(hiding(HiddenField(FieldClass.SUPPLIER)))
    with pytest.raises(PermissionDeniedError):
        no_supplier._ensure_may_write_costs(
            SensitiveResource.SALES_ORDER, [SimpleNamespace(unit_cost=None, supplier_id=SUPPLIER)]
        )
    with pytest.raises(PermissionDeniedError):
        no_supplier._ensure_purchase_orders_writable()
    service(AccessPolicy.for_role(Role.OWNER))._ensure_purchase_orders_writable()


def test_replacing_lines_that_hold_hidden_costs_is_refused() -> None:
    blind = service(hiding(HiddenField(FieldClass.COST)))
    costed = QuotationLine(unit_cost=D("0.5"), supplier_id=None)
    plain = QuotationLine(unit_cost=None, supplier_id=None)
    with pytest.raises(ConflictError) as exc:
        blind._ensure_lines_replaceable(SensitiveResource.QUOTATION, [plain, costed])
    assert exc.value.details == {"code": "hidden_fields_would_be_lost"}
    blind._ensure_lines_replaceable(SensitiveResource.QUOTATION, [plain])
    service(AccessPolicy.for_role(Role.SALES))._ensure_lines_replaceable(
        SensitiveResource.QUOTATION, [costed]
    )
