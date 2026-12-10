"""The one field-visibility policy (ADR 0145): fixed roles keep ADR 0025/0031/0079, custom rules
only ever hide more, delegation never reveals, stored roles fail closed, and generic redaction
(audit changes, exports, webhooks) hides exactly the hidden classes."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.access_policy import (
    EVERYWHERE,
    LOCKED_POLICY,
    RESOURCE_CLASSES,
    SENSITIVE_FIELDS,
    SUPPLIER_MASTER_DATA,
    SYSTEM_POLICY,
    AccessPolicy,
    FieldClass,
    HiddenField,
    SensitiveResource,
    base_hidden,
    cost_documents_visible,
    custom_role_policy,
    field_visible,
    hidden_keys,
    member_policy,
    parse_permissions,
    parse_rules,
    payables_visible,
    redact,
    redact_changes,
    rules_json,
    valid_rule,
    visibility,
)
from app.core.constants import Role
from app.core.permissions import (
    ROLE_ORDER,
    Permission,
    can_reveal_bank_details,
    can_see_costs,
    permissions_for,
)

ROOT = Path(__file__).resolve().parents[2]

permissions = st.frozensets(st.sampled_from(list(Permission)))
rules = st.builds(
    HiddenField,
    st.sampled_from(list(FieldClass)),
    st.one_of(st.none(), st.sampled_from(list(SensitiveResource))),
)
rule_sets = st.frozensets(rules, max_size=8)
policies = st.builds(AccessPolicy.build, permissions, rule_sets)
classes = st.sampled_from(list(FieldClass))
resources = st.sampled_from(list(SensitiveResource))


# ---------------------------------------------------------------- fixed roles keep their rules


@pytest.mark.parametrize("role", ROLE_ORDER)
@pytest.mark.parametrize("resource", list(SensitiveResource))
def test_fixed_roles_see_costs_margins_and_suppliers_exactly_as_before(
    role: Role, resource: SensitiveResource
) -> None:
    policy = AccessPolicy.for_role(role)
    expected = can_see_costs(permissions_for(role))
    for cls in (FieldClass.COST, FieldClass.MARGIN):
        assert field_visible(policy, cls, resource) is expected
    supplier_expected = expected or resource in SUPPLIER_MASTER_DATA
    assert field_visible(policy, FieldClass.SUPPLIER, resource) is supplier_expected


@pytest.mark.parametrize("role", ROLE_ORDER)
def test_fixed_roles_see_bank_numbers_with_bank_reveal_and_document_fields_with_finance(
    role: Role,
) -> None:
    policy = AccessPolicy.for_role(role)
    perms = permissions_for(role)
    assert policy.sees(FieldClass.BANK, SensitiveResource.BANK_ACCOUNT) is (
        can_reveal_bank_details(perms)
    )
    assert policy.sees(FieldClass.BANK, SensitiveResource.DOCUMENT) is (
        Permission.FINANCE_READ in perms
    )


def test_viewer_hides_cost_documents_and_owner_sees_everything() -> None:
    assert not cost_documents_visible(AccessPolicy.for_role(Role.VIEWER))
    owner = AccessPolicy.for_role(Role.OWNER)
    assert all(owner.sees(c, r) for c in FieldClass for r in SensitiveResource)
    assert owner.hidden == frozenset()


def test_system_policy_sees_everything_and_locked_policy_sees_nothing_sensitive() -> None:
    assert all(SYSTEM_POLICY.sees(c, r) for c in FieldClass for r in SensitiveResource)
    assert not any(LOCKED_POLICY.sees(c, r) for c in FieldClass for r in SensitiveResource)
    assert LOCKED_POLICY.permissions == frozenset({Permission.TENANT_READ})


# ---------------------------------------------------------------- properties


@given(policies, rules, classes, resources)
def test_adding_a_rule_never_reveals_anything(
    policy: AccessPolicy, rule: HiddenField, cls: FieldClass, resource: SensitiveResource
) -> None:
    wider = policy.narrow(hidden=[rule])
    if not field_visible(policy, cls, resource):
        assert not field_visible(wider, cls, resource)
    if rule.covers(cls, resource):
        assert not field_visible(wider, cls, resource)


@given(permissions, rule_sets, classes, resources)
def test_rules_never_reveal_what_permissions_hide(
    perms: frozenset[Permission],
    hidden: frozenset[HiddenField],
    cls: FieldClass,
    resource: SensitiveResource,
) -> None:
    base = AccessPolicy.build(perms)
    custom = AccessPolicy.build(perms, hidden)
    assert field_visible(custom, cls, resource) <= field_visible(base, cls, resource)


@given(policies, permissions, classes, resources)
def test_narrowing_permissions_keeps_field_visibility(
    policy: AccessPolicy,
    scope: frozenset[Permission],
    cls: FieldClass,
    resource: SensitiveResource,
) -> None:
    """An API key's scopes cut permissions, never how the member sees fields."""
    key = policy.narrow(permissions=scope)
    assert key.permissions == policy.permissions & scope
    assert field_visible(key, cls, resource) == field_visible(policy, cls, resource)
    assert key.is_within(policy)


@given(policies, policies)
def test_intersection_is_within_both_and_commutes(a: AccessPolicy, b: AccessPolicy) -> None:
    both = a.intersect(b)
    assert both.is_within(a)
    assert both.is_within(b)
    assert both == b.intersect(a)


@given(policies)
def test_is_within_is_reflexive_and_everything_is_within_the_owner(p: AccessPolicy) -> None:
    assert p.is_within(p)
    assert p.is_within(AccessPolicy.for_role(Role.OWNER))


@given(policies, policies)
def test_is_within_means_no_extra_permission_and_no_extra_field(
    a: AccessPolicy, b: AccessPolicy
) -> None:
    if a.is_within(b):
        assert a.permissions <= b.permissions
        for cls in FieldClass:
            for resource in SensitiveResource:
                assert field_visible(a, cls, resource) <= field_visible(b, cls, resource)


def test_a_role_that_sees_costs_is_not_within_one_that_doesnt() -> None:
    sales = AccessPolicy.for_role(Role.SALES)
    blind = AccessPolicy.build(sales.permissions, [HiddenField(FieldClass.COST)])
    assert blind.is_within(sales)
    assert not sales.is_within(blind)


def test_a_rule_on_one_resource_leaves_the_others_visible() -> None:
    policy = AccessPolicy.build(
        permissions_for(Role.SALES),
        [HiddenField(FieldClass.MARGIN, SensitiveResource.QUOTATION)],
    )
    assert not policy.sees(FieldClass.MARGIN, SensitiveResource.QUOTATION)
    assert policy.sees(FieldClass.MARGIN, SensitiveResource.SALES_ORDER)
    assert policy.sees(FieldClass.COST, SensitiveResource.QUOTATION)
    v = visibility(policy, SensitiveResource.QUOTATION)
    assert (v.cost, v.margin, v.supplier) == (True, False, True)
    # Bank details don't appear on quotations, so nothing hides them there.
    assert v.hidden_classes == [FieldClass.MARGIN]


@pytest.mark.parametrize(
    ("hidden", "visible"),
    [
        ([], True),
        ([HiddenField(FieldClass.COST, SensitiveResource.DOCUMENT)], False),
        ([HiddenField(FieldClass.SUPPLIER)], False),
        ([HiddenField(FieldClass.MARGIN)], True),
    ],
)
def test_cost_documents_need_both_cost_and_supplier_on_documents(
    hidden: list[HiddenField], visible: bool
) -> None:
    policy = AccessPolicy.build(permissions_for(Role.FINANCE), hidden)
    assert cost_documents_visible(policy) is visible


# ---------------------------------------------------------------- stored roles


def test_parse_permissions_drops_unknown_and_owner_only_and_adds_tenant_read() -> None:
    parsed = parse_permissions(["trade:read", "workspace:data", "no:such"])
    assert parsed == frozenset({Permission.TRADE_READ, Permission.TENANT_READ})


def test_parse_rules_fails_closed() -> None:
    rules_ = parse_rules(
        [
            {"field_class": "cost", "resource": "quotation"},
            # A resource this code doesn't know: hidden everywhere instead.
            {"field_class": "margin", "resource": "spaceship"},
            # A class we can't enforce is skipped.
            {"field_class": "colour", "resource": None},
            {"field_class": "supplier", "resource": None},
        ]
    )
    assert rules_ == frozenset(
        {
            HiddenField(FieldClass.COST, SensitiveResource.QUOTATION),
            HiddenField(FieldClass.MARGIN),
            HiddenField(FieldClass.SUPPLIER),
        }
    )


@given(rule_sets)
def test_rules_round_trip_through_json(hidden: frozenset[HiddenField]) -> None:
    assert parse_rules(rules_json(hidden)) == hidden


def test_valid_rule_follows_the_resource_table() -> None:
    assert valid_rule(HiddenField(FieldClass.BANK))
    assert valid_rule(HiddenField(FieldClass.SUPPLIER, SensitiveResource.PURCHASE_ORDER))
    assert not valid_rule(HiddenField(FieldClass.MARGIN, SensitiveResource.PURCHASE_ORDER))
    assert not valid_rule(HiddenField(FieldClass.BANK, SensitiveResource.QUOTATION))
    for resource, allowed in RESOURCE_CLASSES.items():
        for cls in FieldClass:
            assert valid_rule(HiddenField(cls, resource)) is (cls in allowed)


def test_member_policy_owner_custom_missing_and_fixed() -> None:
    custom = (["trade:read", "trade:write"], [{"field_class": "cost", "resource": None}])
    assert member_policy(Role.OWNER, custom) == AccessPolicy.for_role(Role.OWNER)
    sales_blind = member_policy(Role.SALES, custom)
    assert sales_blind.can(Permission.TRADE_WRITE)
    assert not sales_blind.sees(FieldClass.COST, SensitiveResource.QUOTATION)
    assert sales_blind.sees(FieldClass.MARGIN, SensitiveResource.QUOTATION)
    assert member_policy(Role.SALES, None, custom_assigned=True) == LOCKED_POLICY
    assert member_policy(Role.FINANCE, None) == AccessPolicy.for_role(Role.FINANCE)


def test_custom_role_policy_with_viewer_permissions_still_hides_by_permissions() -> None:
    policy = custom_role_policy(["trade:read"], [])
    assert policy.hidden >= base_hidden(policy.permissions)
    assert not policy.sees(FieldClass.COST, SensitiveResource.QUOTATION)


# ---------------------------------------------------------------- generic redaction


def test_hidden_keys_follow_the_registry() -> None:
    margin_blind = AccessPolicy.build(permissions_for(Role.SALES), [HiddenField(FieldClass.MARGIN)])
    keys = hidden_keys(margin_blind, SensitiveResource.QUOTATION)
    assert keys == {
        k
        for k, c in SENSITIVE_FIELDS[SensitiveResource.QUOTATION].items()
        if c is FieldClass.MARGIN
    }
    assert "unit_cost" not in keys
    assert hidden_keys(AccessPolicy.for_role(Role.OWNER), SensitiveResource.QUOTATION) == set()


def test_redact_nulls_hidden_fields_at_any_depth_and_leaves_the_input_alone() -> None:
    blind = AccessPolicy.for_role(Role.VIEWER)
    data = {
        "total_amount": "10",
        "cost_total": "8",
        "lines": [{"unit_price": "1", "unit_cost": "0.8", "supplier_id": "s"}],
    }
    out = redact(blind, SensitiveResource.QUOTATION, data)
    assert out == {
        "total_amount": "10",
        "cost_total": None,
        "lines": [{"unit_price": "1", "unit_cost": None, "supplier_id": None}],
    }
    assert data["cost_total"] == "8"
    owner = AccessPolicy.for_role(Role.OWNER)
    assert redact(owner, SensitiveResource.QUOTATION, data) is data


def test_redact_changes_masks_hidden_fields_in_history() -> None:
    blind = AccessPolicy.for_role(Role.VIEWER)
    changes = {
        "cost_total": {"from": "1", "to": "2"},
        "lines.3.unit_cost": {"from": "0.5", "to": "0.6"},
        "notes": {"from": "a", "to": "b"},
        "charges": {"from": None, "to": [{"amount": "5"}]},
    }
    quotation = redact_changes(blind, "quotation", changes)
    assert quotation["cost_total"] == {"changed": True}
    assert quotation["lines.3.unit_cost"] == {"changed": True}
    assert quotation["notes"] == {"from": "a", "to": "b"}
    # Broker charges are logged on the shipment: hidden there.
    shipment = redact_changes(blind, "shipment", changes)
    assert shipment["charges"] == {"changed": True}
    assert shipment["notes"] == {"from": "a", "to": "b"}
    # Subjects without sensitive fields pass through.
    assert redact_changes(blind, "party", changes) == changes


def test_everywhere_covers_every_class() -> None:
    assert {r.field_class for r in EVERYWHERE} == set(FieldClass)
    assert all(r.resource is None for r in EVERYWHERE)


# ---------------------------------------------------------------- one policy function


ALLOWED_BASE_CALLERS = {
    "app/core/access_policy.py",
    "app/core/permissions.py",
}


def _calls(path: Path, names: set[str]) -> list[str]:
    tree = ast.parse(path.read_text())
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name in names:
                found.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def test_every_visibility_decision_goes_through_the_policy() -> None:
    """`can_see_costs` / `can_reveal_bank_details` are the base predicates of the policy; any
    other caller would decide field visibility around custom roles (ADR 0145)."""
    offenders: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if str(path.relative_to(ROOT)) in ALLOWED_BASE_CALLERS:
            continue
        offenders += _calls(path, {"can_see_costs", "can_reveal_bank_details"})
    assert offenders == []


def test_member_permissions_never_come_from_the_fixed_role_table_directly() -> None:
    """Members can hold custom roles: `permissions_for(member.role)` / `ROLE_PERMISSIONS[...]`
    would skip them. Only the role catalogue (fixed roles listed as such) and the policy use it."""
    allowed = {
        "app/core/access_policy.py",
        "app/core/permissions.py",
        # The role catalogue lists each fixed role's own permissions.
        "app/services/access_service.py",
    }
    offenders: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        if rel in allowed:
            continue
        offenders += _calls(path, {"permissions_for"})
        if "ROLE_PERMISSIONS[" in path.read_text():
            offenders.append(rel)
    assert offenders == []


DEPS = ROOT / "app" / "api" / "deps"
POLICY_CALLS = {"field_visible", "cost_documents_visible", "payables_visible"}


def test_every_visibility_flag_a_service_gets_comes_from_the_policy() -> None:
    """In `api/deps.py`, every `costs_visible=` / `suppliers_visible=` / `reveal=` /
    `reveal_sensitive=` handed to a service is a policy call (or a fixed boolean for internal,
    caller-less work), so the paths other modules add (supplier bills, stock and receipts,
    payments out, samples, the consistency view, import of open orders) can't skip it."""
    # app/api/deps is a package since #799: every module of it, as one tree (nodes know their file).
    trees = {f: ast.parse(f.read_text()) for f in sorted(DEPS.glob("*.py"))}
    for f, module in trees.items():
        for sub in ast.walk(module):
            sub.source_file = f.relative_to(ROOT).as_posix()  # type: ignore[attr-defined]
    tree = ast.Module(body=[n for m in trees.values() for n in m.body], type_ignores=[])
    flags = {"costs_visible", "suppliers_visible", "reveal", "reveal_sensitive"}
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.keyword) or node.arg not in flags:
            continue
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, bool):
            continue
        # A helper passing its own parameter on (its callers are checked here too).
        if isinstance(value, ast.Name) and value.id == node.arg:
            continue
        if isinstance(value, ast.Call):
            func = value.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name in POLICY_CALLS:
                continue
        offenders.append(f"{getattr(node, 'source_file', 'app/api/deps')}:{node.lineno} {node.arg}")
    assert offenders == []


@pytest.mark.parametrize(
    "resource",
    [
        SensitiveResource.VENDOR_BILL,
        SensitiveResource.OUTGOING_PAYMENT,
        SensitiveResource.STOCK,
        SensitiveResource.SAMPLE,
    ],
)
def test_buying_and_money_resources_follow_the_cost_rule_for_fixed_roles(
    resource: SensitiveResource,
) -> None:
    for role in ROLE_ORDER:
        policy = AccessPolicy.for_role(role)
        assert policy.sees(FieldClass.COST, resource) is can_see_costs(permissions_for(role))


def test_payables_need_both_cost_and_supplier() -> None:
    finance = AccessPolicy.for_role(Role.FINANCE)
    assert payables_visible(finance, SensitiveResource.VENDOR_BILL)
    no_supplier = AccessPolicy.build(finance.permissions, [HiddenField(FieldClass.SUPPLIER)])
    assert not payables_visible(no_supplier, SensitiveResource.VENDOR_BILL)
    assert not payables_visible(no_supplier, SensitiveResource.OUTGOING_PAYMENT)
    no_bill_costs = AccessPolicy.build(
        finance.permissions, [HiddenField(FieldClass.COST, SensitiveResource.VENDOR_BILL)]
    )
    assert not payables_visible(no_bill_costs, SensitiveResource.VENDOR_BILL)
    assert payables_visible(no_bill_costs, SensitiveResource.OUTGOING_PAYMENT)
    assert not payables_visible(AccessPolicy.for_role(Role.VIEWER), SensitiveResource.VENDOR_BILL)


POLICY_TAKING = {
    "ReportService",
    "ExportService",
    "QuotationService",
    "SalesOrderService",
    "PurchaseOrderService",
    "CostSheetService",
    "ApprovalService",
}


def test_report_export_and_order_services_always_get_the_callers_policy() -> None:
    """Reports (columns, filters, groups, export files) and the order services decide hidden
    fields per class from the policy they are given; one built without it would fall back to the
    fixed-role rule and skip custom roles (ADR 0145). Workers, timers and intake build them on
    purpose without a caller; only `api/deps.py` and the export job are checked here."""
    offenders: list[str] = []
    for path in (*sorted(DEPS.glob("*.py")), ROOT / "app" / "services" / "export_service.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in POLICY_TAKING:
                continue
            if name == "ApprovalService" and not any(k.arg == "appliers" for k in node.keywords):
                continue  # internal approval helpers (appliers, guards) have no reader
            if not any(k.arg == "policy" for k in node.keywords):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} {name}")
    assert offenders == []
