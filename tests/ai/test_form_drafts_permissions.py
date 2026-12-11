"""Draft with AI per-kind permission (#879, ADR 0456 "Draft with AI"): a kind needs the permission
of the route that saves its form (its manual twin). Pure: the table, the filtered kinds list and
the routes' gate set."""

from __future__ import annotations

from app.ai.drafts.kinds import KINDS, DraftKind
from app.core.constants import Role
from app.core.permissions import Permission, permissions_for
from app.services.ai_draft_service import DRAFT_PERMISSIONS, kinds

TW, MW, FW, SM = (
    Permission.TRADE_WRITE,
    Permission.MASTER_WRITE,
    Permission.FINANCE_WRITE,
    Permission.SETTINGS_MANAGE,
)

# The table of #879 §2 (plus `lc_application`, approved on #879: `POST /letters-of-credit` with
# role applicant needs `finance:write`).
TABLE: dict[str, Permission] = {
    "quotation": TW,
    "party": MW,
    "contact": MW,
    "message": TW,
    "sales_order": TW,
    "purchase_order": TW,
    "product": MW,
    "registration": SM,
    "company_profile": SM,
    "shipment_booking": TW,
    "packing_list": TW,
    "product_dg": MW,
    "party_document_requirements": MW,
    "credit_note": FW,
    "price_list": MW,
    "cost_sheet": TW,
    "counter_offer": TW,
    "lc_application": FW,
}


def test_ac6_kind_permissions_table() -> None:
    for kind, spec in KINDS.items():
        assert spec.permission in {TW, MW, FW, SM}, kind
        if kind.value in TABLE:
            assert spec.permission is TABLE[kind.value], kind
    # Every kind on this base is in the table (a new kind must be added here on purpose).
    assert {k.value for k in KINDS} <= set(TABLE)
    assert frozenset(s.permission for s in KINDS.values()) == DRAFT_PERMISSIONS
    assert {TW, MW, FW, SM} == DRAFT_PERMISSIONS
    # `message` is not widened to approvals:decide.
    assert KINDS[DraftKind.MESSAGE].permission is TW


def _listed(permissions: frozenset[Permission] | None) -> list[str]:
    return [k.kind.value for k in kinds(permissions)]


def test_ac6_kinds_filtered() -> None:
    order = [k.value for k in KINDS]
    assert _listed(None) == order
    finance = permissions_for(Role.FINANCE)
    listed = _listed(finance)
    assert listed == [k for k in order if KINDS[DraftKind(k)].permission in finance]
    assert "credit_note" in listed
    assert "lc_application" in listed
    assert not {"party", "quotation", "price_list", "registration"} & set(listed)
    assert _listed(frozenset({FW})) == listed  # finance's only draft permission
    for role in (Role.SALES, Role.OPERATIONS, Role.PURCHASING):
        got = set(_listed(permissions_for(role)))
        assert {"quotation", "party", "price_list", "message", "product"} <= got, role
        assert not {"credit_note", "lc_application", "registration", "company_profile"} & got
    admin = set(_listed(permissions_for(Role.ADMIN)))
    assert {"registration", "company_profile", "quotation", "party"} <= admin
    assert not {"credit_note", "lc_application"} & admin
    assert _listed(permissions_for(Role.OWNER)) == order
    assert _listed(permissions_for(Role.VIEWER)) == []
    assert _listed(frozenset()) == []
    # A custom role gets exactly what its permissions allow.
    assert _listed(frozenset({SM})) == ["registration", "company_profile"]
