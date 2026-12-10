"""The portal session: who an outside person is in one workspace, and what the portal lets them do
(ADR 0410 §5). Never a member: no role, no permissions, only their party's records."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from app.core.constants import ExternalUserKind
from app.core.shipment_constants import MilestoneCode

# The workspace a portal request is about, when the person is an outside contact of several.
WORKSPACE_HEADER = "X-Portal-Workspace"
# `external_users.last_seen_at` moves at most this often per person (no write per request).
LAST_SEEN_EVERY = timedelta(minutes=15)


class PortalErrorCode(StrEnum):
    SIGN_IN_REQUIRED = "portal_sign_in_required"
    ACCESS_SUSPENDED = "portal_access_suspended"
    NOT_INVITED = "portal_not_invited"
    WORKSPACE_REQUIRED = "portal_workspace_required"
    # The auth provider couldn't be asked for the verified email (first sign-in): retry.
    SIGN_IN_UNAVAILABLE = "portal_sign_in_unavailable"


class UploadKind(StrEnum):
    """What an outside person may upload to a record in scope (the portal uploads tickets)."""

    CHECKLIST = "checklist"
    SHIPPING_BILL = "shipping_bill"
    BL_DRAFT = "bl_draft"
    BOOKING_CONFIRMATION = "booking_confirmation"
    COA = "coa"
    PACKING_LIST = "packing_list"
    OTHER = "other"


@dataclass(frozen=True)
class PortalCapabilitySet:
    shipments: bool
    orders: bool
    invoices: bool
    purchase_orders: bool
    upload_kinds: tuple[UploadKind, ...]
    milestone_codes: tuple[MilestoneCode, ...]


CAPABILITIES: dict[ExternalUserKind, PortalCapabilitySet] = {
    ExternalUserKind.CHA: PortalCapabilitySet(
        shipments=True,
        orders=False,
        invoices=False,
        purchase_orders=False,
        upload_kinds=(UploadKind.CHECKLIST, UploadKind.SHIPPING_BILL, UploadKind.OTHER),
        milestone_codes=(MilestoneCode.CUSTOMS_CLEARED, MilestoneCode.GATE_IN),
    ),
    ExternalUserKind.FORWARDER: PortalCapabilitySet(
        shipments=True,
        orders=False,
        invoices=False,
        purchase_orders=False,
        upload_kinds=(UploadKind.BL_DRAFT, UploadKind.BOOKING_CONFIRMATION, UploadKind.OTHER),
        milestone_codes=(
            MilestoneCode.GATE_IN,
            MilestoneCode.LOADED,
            MilestoneCode.SAILED,
            MilestoneCode.TRANSHIPMENT,
            MilestoneCode.ARRIVED,
            MilestoneCode.DISCHARGED,
            MilestoneCode.DELIVERED,
        ),
    ),
    # A buyer sees their party's orders, invoices and the shipments under them; uploads nothing.
    ExternalUserKind.BUYER: PortalCapabilitySet(
        shipments=True,
        orders=True,
        invoices=True,
        purchase_orders=False,
        upload_kinds=(),
        milestone_codes=(),
    ),
    ExternalUserKind.SUPPLIER: PortalCapabilitySet(
        shipments=False,
        orders=False,
        invoices=False,
        purchase_orders=True,
        upload_kinds=(UploadKind.COA, UploadKind.PACKING_LIST, UploadKind.OTHER),
        milestone_codes=(MilestoneCode.CARGO_READY,),
    ),
}


@dataclass(frozen=True)
class PortalSession:
    """The resolved outside person for one request. `shipment_ids` / `purchase_order_ids` are the
    granted records in `selected` mode; in `all_for_party` mode they are empty and the portal
    reads evaluate the party predicate at read time (ADR 0410 §2)."""

    tenant_id: uuid.UUID
    external_user_id: uuid.UUID
    party_id: uuid.UUID
    kind: ExternalUserKind
    language: str
    access_mode: str
    shipment_ids: frozenset[uuid.UUID]
    purchase_order_ids: frozenset[uuid.UUID]
