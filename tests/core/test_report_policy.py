"""Reports under the field policy (ADR 0145, ADRs 0109-0111): each COSTS column, filter and group
names its class, fixed roles see what `can_see_costs` allowed, and a custom role hides exactly
the classes it hides, on the record the report is about."""

from __future__ import annotations

import pytest

from app.core.access_policy import AccessPolicy, FieldClass, HiddenField, SensitiveResource
from app.core.constants import Role
from app.core.permissions import ROLE_ORDER, Permission, can_see_costs, permissions_for
from app.core.report_constants import ReportKey, Sensitivity
from app.core.reports import CATALOGUE, Report, Visibility, report_visibility, visible

BOOK = CATALOGUE[ReportKey.ORDER_BOOK]
SALES = permissions_for(Role.SALES)


def _keys(r: Report) -> tuple[set[str], set[str], set[str]]:
    return {c.key for c in r.columns}, {f.key for f in r.filters}, {g.key for g in r.groups}


def test_every_cost_sensitive_item_names_its_class() -> None:
    for report in CATALOGUE.values():
        for item in (*report.columns, *report.filters, *report.groups):
            if item.sensitivity is Sensitivity.COSTS:
                assert item.field_class is not None, (report.key, item.key)


@pytest.mark.parametrize("role", ROLE_ORDER)
def test_fixed_roles_see_report_costs_as_before(role: Role) -> None:
    vis = report_visibility(AccessPolicy.for_role(role), BOOK)
    expected = can_see_costs(permissions_for(role))
    for cls in (FieldClass.COST, FieldClass.MARGIN, FieldClass.SUPPLIER):
        assert vis.allows(Sensitivity.COSTS, cls) is expected
    assert vis.amounts is (Permission.FINANCE_READ in permissions_for(role))


@pytest.mark.parametrize(
    ("hidden", "gone"),
    [
        (HiddenField(FieldClass.MARGIN), {"margin_pct"}),
        (
            HiddenField(FieldClass.COST, SensitiveResource.SALES_ORDER),
            {"unit_cost", "balance_cost"},
        ),
        (HiddenField(FieldClass.SUPPLIER), {"supplier"}),
        # A rule on another record leaves the order book alone.
        (HiddenField(FieldClass.COST, SensitiveResource.QUOTATION), set()),
    ],
)
def test_a_custom_role_hides_exactly_its_classes(hidden: HiddenField, gone: set[str]) -> None:
    policy = AccessPolicy.build(SALES, [hidden])
    columns, filters, groups = _keys(visible(BOOK, report_visibility(policy, BOOK)))
    everything = {"supplier", "unit_cost", "balance_cost", "margin_pct"}
    assert columns & everything == everything - gone
    supplier_hidden = "supplier" in gone
    assert ("supplier_id" in filters) is not supplier_hidden
    assert ("supplier" in groups) is not supplier_hidden


def test_legacy_visibility_still_hides_every_class_together() -> None:
    none = Visibility(costs=False, amounts=True)
    for cls in (None, FieldClass.COST, FieldClass.MARGIN, FieldClass.SUPPLIER):
        assert not none.allows(Sensitivity.COSTS, cls)
    assert none.allows(Sensitivity.AMOUNTS)
    assert none.allows(Sensitivity.NONE)
