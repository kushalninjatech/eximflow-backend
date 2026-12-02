"""Who may do what, and who may see which sensitive fields: the one policy (ADR 0145).

A caller's access is an `AccessPolicy`: the permissions they hold plus the sensitive fields hidden
from them. It is built once per request (member, custom role, API key) and every enforcement point
asks the same function, `field_visible(policy, field_class, resource)`, whether a class of fields
may be shown on a resource. Nothing else decides it: services, list and report columns, exports,
search, documents, message attachments, record history, Purser and webhook payloads all route
through here (a test fails on any other caller of the base predicates).

Four classes of fields can be hidden:

- `cost`: what we pay suppliers (unit costs, cost totals, purchase-order amounts, broker charges,
  landed cost, supplier-cost documents);
- `margin`: margin amounts and percentages, the margin floor and margin approvals;
- `supplier`: who the supplier is on sales-side records and purchase orders;
- `bank`: full bank account numbers, IBANs and SWIFT codes (masked, never removed).

Fixed roles keep ADR 0025: cost, margin and supplier are visible with `finance:read` or
`trade:write`; full bank details with `bank:reveal`. A custom role can only hide more, per class
and per resource (or everywhere), never reveal what its permissions don't allow. Narrowing a
policy (an API key's scopes, a webhook's role) intersects permissions and unions hidden fields, so
a delegated credential never sees more than the member behind it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.core.constants import Role
from app.core.permissions import (
    Permission,
    can_reveal_bank_details,
    can_see_costs,
    permissions_for,
)
from app.core.platform_constants import ALWAYS_GRANTED, ASSIGNABLE_PERMISSIONS


class FieldClass(StrEnum):
    COST = "cost"
    MARGIN = "margin"
    SUPPLIER = "supplier"
    BANK = "bank"


class SensitiveResource(StrEnum):
    """Where sensitive fields appear. A hidden-field rule names one, or none for everywhere."""

    QUOTATION = "quotation"
    SALES_ORDER = "sales_order"
    PURCHASE_ORDER = "purchase_order"
    COST_SHEET = "cost_sheet"
    # Freight quotes, landed cost and the exception planner's cost comparisons.
    FREIGHT = "freight"
    CUSTOMS_JOB = "customs_job"
    # Supplier-cost documents (supplier POs, anything belonging to a purchase order) and the
    # bank fields read from documents.
    DOCUMENT = "document"
    APPROVAL = "approval"
    # Company and party bank accounts.
    BANK_ACCOUNT = "bank_account"
    # Supplier bills (what we owe suppliers) and money paid out to them.
    VENDOR_BILL = "vendor_bill"
    OUTGOING_PAYMENT = "outgoing_payment"
    # Lots and goods receipts: the purchase price of stock and who supplied it.
    STOCK = "stock"
    # Sample requests: what the goods and the courier cost us.
    SAMPLE = "sample"
    # A product's approved suppliers: who they are and the last price we paid.
    PRODUCT_SUPPLIER = "product_supplier"


# Which classes can appear on each resource (a rule outside these is refused as meaningless).
RESOURCE_CLASSES: dict[SensitiveResource, frozenset[FieldClass]] = {
    SensitiveResource.QUOTATION: frozenset(
        {FieldClass.COST, FieldClass.MARGIN, FieldClass.SUPPLIER}
    ),
    SensitiveResource.SALES_ORDER: frozenset(
        {FieldClass.COST, FieldClass.MARGIN, FieldClass.SUPPLIER}
    ),
    SensitiveResource.PURCHASE_ORDER: frozenset({FieldClass.COST, FieldClass.SUPPLIER}),
    SensitiveResource.COST_SHEET: frozenset({FieldClass.COST, FieldClass.MARGIN}),
    SensitiveResource.FREIGHT: frozenset({FieldClass.COST}),
    SensitiveResource.CUSTOMS_JOB: frozenset({FieldClass.COST}),
    SensitiveResource.DOCUMENT: frozenset({FieldClass.COST, FieldClass.SUPPLIER, FieldClass.BANK}),
    SensitiveResource.APPROVAL: frozenset({FieldClass.COST}),
    SensitiveResource.BANK_ACCOUNT: frozenset({FieldClass.BANK}),
    SensitiveResource.VENDOR_BILL: frozenset({FieldClass.COST, FieldClass.SUPPLIER}),
    SensitiveResource.OUTGOING_PAYMENT: frozenset({FieldClass.COST, FieldClass.SUPPLIER}),
    SensitiveResource.STOCK: frozenset({FieldClass.COST, FieldClass.SUPPLIER}),
    SensitiveResource.SAMPLE: frozenset({FieldClass.COST}),
    SensitiveResource.PRODUCT_SUPPLIER: frozenset({FieldClass.COST, FieldClass.SUPPLIER}),
}

# The fields of each class, by resource, as they appear in API reads, audit changes, export
# columns and webhook payloads. Generic redaction (`redact`) works from this table; typed read
# builders null the same names.
_COSTED_LINE = {
    "unit_cost": FieldClass.COST,
    "cost_source": FieldClass.COST,
    "cost_source_ref": FieldClass.COST,
    "cost_total": FieldClass.COST,
    "supplier_id": FieldClass.SUPPLIER,
    "supplier_name": FieldClass.SUPPLIER,
    "margin_amount": FieldClass.MARGIN,
    "margin_pct": FieldClass.MARGIN,
}
PO_AMOUNTS = (
    "freight_amount",
    "insurance_amount",
    "insurance_rate_pct",
    "discount_pct",
    "discount_amount",
    "subtotal_amount",
    "discount_total",
    "goods_amount",
    "insurance_total",
    "total_amount",
    "cost_total",
    "margin_amount",
    "margin_pct",
    # The duty we expect to pay on an import (ADR 0139).
    "expected_duty_amount",
    "expected_duty_note",
)
PO_LINE_AMOUNTS = ("unit_price", "line_amount", "line_discount", "line_total")
SENSITIVE_FIELDS: dict[SensitiveResource, dict[str, FieldClass]] = {
    SensitiveResource.QUOTATION: {
        **_COSTED_LINE,
        "approved_margin_pct": FieldClass.MARGIN,
        "margin_approval_pct": FieldClass.MARGIN,
        "floor_pct": FieldClass.MARGIN,
    },
    SensitiveResource.SALES_ORDER: dict(_COSTED_LINE),
    SensitiveResource.PURCHASE_ORDER: {
        **dict.fromkeys(PO_AMOUNTS, FieldClass.COST),
        **dict.fromkeys(PO_LINE_AMOUNTS, FieldClass.COST),
        "supplier_id": FieldClass.SUPPLIER,
        "supplier_name": FieldClass.SUPPLIER,
    },
    SensitiveResource.COST_SHEET: {
        "unit_cost": FieldClass.COST,
        "cost_total": FieldClass.COST,
        "margin_amount": FieldClass.MARGIN,
        "margin_pct": FieldClass.MARGIN,
    },
    SensitiveResource.FREIGHT: {
        "landed_amount": FieldClass.COST,
        "total_amount": FieldClass.COST,
        "charges": FieldClass.COST,
    },
    SensitiveResource.CUSTOMS_JOB: {
        "charges": FieldClass.COST,
        "charge_totals": FieldClass.COST,
    },
    SensitiveResource.DOCUMENT: {},
    SensitiveResource.APPROVAL: {"money": FieldClass.COST},
    SensitiveResource.VENDOR_BILL: {
        "subtotal_amount": FieldClass.COST,
        "settled_amount": FieldClass.COST,
        "unit_price": FieldClass.COST,
        "line_amount": FieldClass.COST,
        "freight_amount": FieldClass.COST,
        "other_charges_amount": FieldClass.COST,
        "tax_amount": FieldClass.COST,
        "stated_total_amount": FieldClass.COST,
        "total_amount": FieldClass.COST,
        "supplier_id": FieldClass.SUPPLIER,
        "supplier_name": FieldClass.SUPPLIER,
    },
    SensitiveResource.OUTGOING_PAYMENT: {
        "amount": FieldClass.COST,
        "converted_amount": FieldClass.COST,
        "payee_party_id": FieldClass.SUPPLIER,
        "payee_name": FieldClass.SUPPLIER,
    },
    SensitiveResource.STOCK: {
        "unit_cost": FieldClass.COST,
        "cost_currency": FieldClass.COST,
        "supplier_id": FieldClass.SUPPLIER,
        "supplier_name": FieldClass.SUPPLIER,
    },
    SensitiveResource.SAMPLE: {
        "goods_cost": FieldClass.COST,
        "courier_cost": FieldClass.COST,
        "total_cost": FieldClass.COST,
        "cost_currency": FieldClass.COST,
    },
    SensitiveResource.PRODUCT_SUPPLIER: {
        "last_price": FieldClass.COST,
        "last_price_currency": FieldClass.COST,
        "last_purchase_order_ref": FieldClass.COST,
        "supplier_id": FieldClass.SUPPLIER,
        "supplier_name": FieldClass.SUPPLIER,
    },
    SensitiveResource.BANK_ACCOUNT: {
        "account_number": FieldClass.BANK,
        "iban": FieldClass.BANK,
        "swift": FieldClass.BANK,
        "routing_code": FieldClass.BANK,
        "ad_code": FieldClass.BANK,
    },
}


# Resources whose supplier field is master data rather than a commercial secret: permissions
# alone don't hide it there (custom rules can).
SUPPLIER_MASTER_DATA: frozenset[SensitiveResource] = frozenset({SensitiveResource.PRODUCT_SUPPLIER})


@dataclass(frozen=True, order=True)
class HiddenField:
    """One rule: `field_class` is hidden on `resource`, or everywhere when it is None."""

    field_class: FieldClass
    resource: SensitiveResource | None = None

    def covers(self, field_class: FieldClass, resource: SensitiveResource) -> bool:
        return self.field_class is field_class and (
            self.resource is None or self.resource is resource
        )


EVERYWHERE = frozenset(HiddenField(c) for c in FieldClass)


def base_hidden(permissions: Iterable[Permission]) -> frozenset[HiddenField]:
    """What permissions alone hide (ADR 0025, 0031, 0079): the floor every policy starts from.

    Costs and margins: everywhere without `finance:read` or `trade:write`; suppliers likewise on
    every resource but supplier master data. Bank details: full numbers on bank accounts need
    `bank:reveal` (ADR 0079); bank fields read from documents need `finance:read` (ADR 0031)."""
    perms = frozenset(permissions)
    hidden: set[HiddenField] = set()
    if not can_see_costs(perms):
        hidden |= {HiddenField(FieldClass.COST), HiddenField(FieldClass.MARGIN)}
        # Supplier identity on sales-side records and purchase orders (ADR 0025). A product's
        # approved suppliers are supplier master data, open to every reader of products
        # (ADR 0134); a custom role can still hide them.
        hidden |= {
            HiddenField(FieldClass.SUPPLIER, r)
            for r in SensitiveResource
            if r not in SUPPLIER_MASTER_DATA
        }
    if not can_reveal_bank_details(perms):
        hidden |= {
            HiddenField(FieldClass.BANK, r)
            for r in SensitiveResource
            if r is not SensitiveResource.DOCUMENT and FieldClass.BANK in RESOURCE_CLASSES[r]
        }
    if Permission.FINANCE_READ not in perms:
        hidden.add(HiddenField(FieldClass.BANK, SensitiveResource.DOCUMENT))
    return frozenset(hidden)


@dataclass(frozen=True)
class FieldVisibility:
    """The answers for one resource, for read builders that redact several classes."""

    cost: bool
    margin: bool
    supplier: bool
    bank: bool

    @property
    def hidden_classes(self) -> list[FieldClass]:
        flags = {
            FieldClass.COST: self.cost,
            FieldClass.MARGIN: self.margin,
            FieldClass.SUPPLIER: self.supplier,
            FieldClass.BANK: self.bank,
        }
        return [c for c in FieldClass if not flags[c]]


@dataclass(frozen=True)
class AccessPolicy:
    """Permissions plus the explicit set of hidden fields (already including `base_hidden`)."""

    permissions: frozenset[Permission]
    hidden: frozenset[HiddenField] = frozenset()

    @classmethod
    def build(
        cls, permissions: Iterable[Permission], rules: Iterable[HiddenField] = ()
    ) -> AccessPolicy:
        perms = frozenset(permissions)
        return cls(perms, base_hidden(perms) | frozenset(rules))

    @classmethod
    def for_role(cls, role: Role) -> AccessPolicy:
        return cls.build(permissions_for(role))

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions

    def sees(self, field_class: FieldClass, resource: SensitiveResource) -> bool:
        return field_visible(self, field_class, resource)

    def visibility(self, resource: SensitiveResource) -> FieldVisibility:
        return visibility(self, resource)

    def narrow(
        self,
        *,
        permissions: Iterable[Permission] | None = None,
        hidden: Iterable[HiddenField] = (),
    ) -> AccessPolicy:
        """At most these permissions and at least these hidden fields (a key's scopes, a
        webhook subscription's role). Field visibility never grows."""
        perms = (
            self.permissions if permissions is None else self.permissions & frozenset(permissions)
        )
        return AccessPolicy(perms, self.hidden | frozenset(hidden))

    def intersect(self, other: AccessPolicy) -> AccessPolicy:
        return AccessPolicy(self.permissions & other.permissions, self.hidden | other.hidden)

    def is_within(self, other: AccessPolicy) -> bool:
        """Grants nothing `other` doesn't: no extra permission, no field `other` can't see. Used
        so nobody creates or assigns a role (or a key) that sees more than they do."""
        if not self.permissions <= other.permissions:
            return False
        return all(
            other.sees(c, r) or not self.sees(c, r) for c in FieldClass for r in SensitiveResource
        )


# Full access for system contexts (workers, timers, the outbox) that act for nobody in particular.
SYSTEM_POLICY = AccessPolicy(frozenset(Permission), frozenset())


def field_visible(
    policy: AccessPolicy, field_class: FieldClass, resource: SensitiveResource
) -> bool:
    """THE policy function: may `policy` see `field_class` fields on `resource`?"""
    return not any(rule.covers(field_class, resource) for rule in policy.hidden)


def visibility(policy: AccessPolicy, resource: SensitiveResource) -> FieldVisibility:
    return FieldVisibility(
        cost=field_visible(policy, FieldClass.COST, resource),
        margin=field_visible(policy, FieldClass.MARGIN, resource),
        supplier=field_visible(policy, FieldClass.SUPPLIER, resource),
        bank=field_visible(policy, FieldClass.BANK, resource),
    )


def cost_documents_visible(policy: AccessPolicy) -> bool:
    """Supplier-cost documents (a supplier PO shows both what we pay and to whom) are shown
    only to policies that see both cost and supplier on documents."""
    return field_visible(policy, FieldClass.COST, SensitiveResource.DOCUMENT) and field_visible(
        policy, FieldClass.SUPPLIER, SensitiveResource.DOCUMENT
    )


def payables_visible(policy: AccessPolicy, resource: SensitiveResource) -> bool:
    """Supplier bills and payments to suppliers are what we pay and to whom: shown only to
    policies that see both cost and supplier on them (ADR 0145)."""
    return field_visible(policy, FieldClass.COST, resource) and field_visible(
        policy, FieldClass.SUPPLIER, resource
    )


def hidden_keys(policy: AccessPolicy, resource: SensitiveResource) -> frozenset[str]:
    """The field names `policy` may not see on `resource`."""
    return frozenset(
        name
        for name, cls in SENSITIVE_FIELDS[resource].items()
        if not field_visible(policy, cls, resource)
    )


def redact(policy: AccessPolicy, resource: SensitiveResource, data: Any) -> Any:
    """A copy of `data` (dicts and lists, any depth) with every hidden field's value set to
    None. Used where values travel as plain JSON: audit changes, export rows, webhook payloads."""
    keys = hidden_keys(policy, resource)
    if not keys:
        return data
    return _redact(data, keys)


def _redact(value: Any, keys: frozenset[str]) -> Any:
    if isinstance(value, Mapping):
        return {k: (None if k in keys else _redact(v, keys)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, keys) for v in value]
    return value


def valid_rule(rule: HiddenField) -> bool:
    return rule.resource is None or rule.field_class in RESOURCE_CLASSES[rule.resource]


# ---------------------------------------------------------------- stored roles


def parse_permissions(values: Iterable[str]) -> frozenset[Permission]:
    """A custom role's stored permissions. Unknown values (a permission since renamed) are
    dropped, owner-only powers are never granted, and every role can see its workspace."""
    known = {p.value: p for p in Permission}
    granted = {known[v] for v in values if v in known} & ASSIGNABLE_PERMISSIONS
    return frozenset(granted | ALWAYS_GRANTED)


def parse_rules(values: Iterable[Mapping[str, Any]]) -> frozenset[HiddenField]:
    """A custom role's stored hidden fields. Fails closed: a rule naming a resource this code
    doesn't know hides its class everywhere; an unknown class can't be enforced and is skipped."""
    rules: set[HiddenField] = set()
    classes = {c.value: c for c in FieldClass}
    resources = {r.value: r for r in SensitiveResource}
    for value in values:
        field_class = classes.get(str(value.get("field_class")))
        if field_class is None:
            continue
        raw = value.get("resource")
        resource = resources.get(str(raw)) if raw is not None else None
        rules.add(HiddenField(field_class, resource))
    return frozenset(rules)


def rules_json(rules: Iterable[HiddenField]) -> list[dict[str, str | None]]:
    return [
        {"field_class": r.field_class.value, "resource": r.resource.value if r.resource else None}
        for r in sorted(rules, key=lambda r: (r.field_class.value, r.resource or ""))
    ]


def custom_role_policy(
    permissions: Iterable[str], hidden: Iterable[Mapping[str, Any]]
) -> AccessPolicy:
    return AccessPolicy.build(parse_permissions(permissions), parse_rules(hidden))


# What a member assigned a role that no longer exists (or can't be read) gets: the workspace
# and nothing sensitive.
LOCKED_POLICY = AccessPolicy(frozenset({Permission.TENANT_READ}), EVERYWHERE)


def member_policy(
    role: Role,
    custom: tuple[Iterable[str], Iterable[Mapping[str, Any]]] | None,
    *,
    custom_assigned: bool = False,
) -> AccessPolicy:
    """A member's access: their custom role when one is assigned, else their fixed role. Owners
    always have the owner's access (they can't be locked out). `custom_assigned` without a
    readable role (archived under them, or a race) fails closed."""
    if role is Role.OWNER:
        return AccessPolicy.for_role(Role.OWNER)
    if custom is not None:
        return custom_role_policy(*custom)
    if custom_assigned:
        return LOCKED_POLICY
    return AccessPolicy.for_role(role)


# ---------------------------------------------------------------- record history


# The resources whose fields appear in each subject's audit `changes` (a customs job's charges
# are logged on its shipment, a cost sheet on its quotation).
HISTORY_RESOURCES: dict[str, tuple[SensitiveResource, ...]] = {
    "quotation": (SensitiveResource.QUOTATION, SensitiveResource.COST_SHEET),
    "sales_order": (SensitiveResource.SALES_ORDER,),
    "purchase_order": (SensitiveResource.PURCHASE_ORDER,),
    "shipment": (SensitiveResource.CUSTOMS_JOB,),
    "freight_quote": (SensitiveResource.FREIGHT,),
    "approval": (SensitiveResource.APPROVAL,),
    "vendor_bill": (SensitiveResource.VENDOR_BILL,),
    "outgoing_payment": (SensitiveResource.OUTGOING_PAYMENT,),
    "lot": (SensitiveResource.STOCK,),
    "goods_receipt": (SensitiveResource.STOCK,),
    "sample": (SensitiveResource.SAMPLE,),
}
HIDDEN_CHANGE: dict[str, Any] = {"changed": True}


def history_hidden_keys(policy: AccessPolicy, subject_type: str) -> frozenset[str]:
    keys: set[str] = set()
    for resource in HISTORY_RESOURCES.get(subject_type, ()):
        keys |= hidden_keys(policy, resource)
    return frozenset(keys)


def redact_changes(
    policy: AccessPolicy, subject_type: str, changes: Mapping[str, Any]
) -> dict[str, Any]:
    """An audit entry's `changes` as `policy` may see them: a hidden field (also as the last part
    of a dotted path, `lines.<id>.unit_cost`) becomes `{"changed": true}`, which history shows
    as masked; hidden keys inside nested values are nulled."""
    keys = history_hidden_keys(policy, subject_type)
    if not keys:
        return dict(changes)
    out: dict[str, Any] = {}
    for key, value in changes.items():
        if key.rsplit(".", 1)[-1] in keys:
            out[key] = dict(HIDDEN_CHANGE)
        else:
            out[key] = _redact(value, keys)
    return out
