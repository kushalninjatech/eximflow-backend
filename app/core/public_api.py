"""The public API (ADR 0146): which operations a workspace API key may call, and with which scope.

The public API is the same contract as the app's (same paths, schemas and errors), restricted to
the operations listed here. Each is flagged `x-public: true` with its `x-api-scope` in the OpenAPI
document, and `make openapi-public` exports just these. A key calling anything else gets 403
`api_key_route_not_public`, whatever its scopes; management of keys, roles, members, webhooks,
approvals, messages and money movements is never public.

Keys are operation ids (endpoint function names, ADR 0065): stable when routers move, and a test
fails if one no longer exists.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from app.core.platform_constants import ApiScope

PUBLIC_EXTENSION: Final = "x-public"
SCOPE_EXTENSION: Final = "x-api-scope"
API_KEY_SCHEME: Final = "ApiKey"

_S = ApiScope
PUBLIC_OPERATIONS: Final[Mapping[str, ApiScope]] = {
    # shipments
    "list_shipments": _S.SHIPMENTS_READ,
    "get_shipment": _S.SHIPMENTS_READ,
    "create_shipment": _S.SHIPMENTS_WRITE,
    "update_shipment": _S.SHIPMENTS_WRITE,
    "list_lines": _S.SHIPMENTS_READ,
    "get_line": _S.SHIPMENTS_READ,
    "list_containers": _S.SHIPMENTS_READ,
    "list_milestones": _S.SHIPMENTS_READ,
    "list_bookings": _S.SHIPMENTS_READ,
    "list_track_changes": _S.SHIPMENTS_READ,
    "list_transport_documents": _S.SHIPMENTS_READ,
    "get_transport_document": _S.SHIPMENTS_READ,
    # orders
    "list_requirements": _S.ORDERS_READ,
    "get_requirement": _S.ORDERS_READ,
    "list_quotations": _S.ORDERS_READ,
    "get_quotation": _S.ORDERS_READ,
    "list_sales_orders": _S.ORDERS_READ,
    "get_sales_order": _S.ORDERS_READ,
    "list_purchase_orders": _S.ORDERS_READ,
    "get_purchase_order": _S.ORDERS_READ,
    "create_requirement": _S.ORDERS_WRITE,
    "update_requirement": _S.ORDERS_WRITE,
    # parties
    "list_parties": _S.PARTIES_READ,
    "get_party": _S.PARTIES_READ,
    "create_party": _S.PARTIES_WRITE,
    "update_party": _S.PARTIES_WRITE,
    "list_contacts": _S.PARTIES_READ,
    "get_contact": _S.PARTIES_READ,
    "add_contact": _S.PARTIES_WRITE,
    "update_contact": _S.PARTIES_WRITE,
    "list_addresses": _S.PARTIES_READ,
    "get_address": _S.PARTIES_READ,
    "add_address": _S.PARTIES_WRITE,
    "update_address": _S.PARTIES_WRITE,
    # products
    "list_products": _S.PRODUCTS_READ,
    "get_product": _S.PRODUCTS_READ,
    "create_product": _S.PRODUCTS_WRITE,
    "update_product": _S.PRODUCTS_WRITE,
    # documents
    "list_documents": _S.DOCUMENTS_READ,
    "get_document": _S.DOCUMENTS_READ,
    "download_document": _S.DOCUMENTS_READ,
    # money
    "list_invoices": _S.INVOICES_READ,
    "get_invoice": _S.INVOICES_READ,
    "list_payments": _S.PAYMENTS_READ,
    "get_payment": _S.PAYMENTS_READ,
    # reference data
    "list_countries": _S.REFERENCE_READ,
    "list_currencies": _S.REFERENCE_READ,
    "list_ports": _S.REFERENCE_READ,
    "get_port": _S.REFERENCE_READ,
    "list_incoterms": _S.REFERENCE_READ,
    "list_units": _S.REFERENCE_READ,
    "list_package_types": _S.REFERENCE_READ,
    "list_container_types": _S.REFERENCE_READ,
    "list_imdg_classes": _S.REFERENCE_READ,
    "search_hs": _S.REFERENCE_READ,
}


def required_scope(operation: str | None) -> ApiScope | None:
    """The scope an operation needs from a key; None when keys may not call it at all."""
    if operation is None:
        return None
    return PUBLIC_OPERATIONS.get(operation)


def operations_for(scope: ApiScope) -> list[str]:
    return sorted(op for op, s in PUBLIC_OPERATIONS.items() if s is scope)


def public_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The public subset of an OpenAPI document: only `x-public` operations, and only the
    component schemas they reach (transitively). Pure; the input is not modified."""
    paths: dict[str, Any] = {}
    for path, item in spec.get("paths", {}).items():
        kept = {
            m: op for m, op in item.items() if isinstance(op, dict) and op.get(PUBLIC_EXTENSION)
        }
        if kept:
            paths[path] = kept
    components = spec.get("components", {})
    schemas: Mapping[str, Any] = components.get("schemas", {})
    wanted: set[str] = set()
    pending = list(_refs(paths))
    while pending:
        name = pending.pop()
        if name in wanted or name not in schemas:
            continue
        wanted.add(name)
        pending.extend(_refs(schemas[name]))
    out: dict[str, Any] = {k: v for k, v in spec.items() if k not in ("paths", "components")}
    out["paths"] = paths
    out["components"] = {
        **{k: v for k, v in components.items() if k != "schemas"},
        "schemas": {k: schemas[k] for k in sorted(wanted)},
    }
    info = dict(out.get("info", {}))
    info["title"] = f"{info.get('title', 'EximFlow')} public API"
    out["info"] = info
    return out


def _refs(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.append(ref.rsplit("/", 1)[-1])
        for v in value.values():
            found.extend(_refs(v))
    elif isinstance(value, list):
        for v in value:
            found.extend(_refs(v))
    return found
