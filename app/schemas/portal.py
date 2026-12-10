"""What the portal shows an outside person (ADR 0410 §4): allow-listed models of their own, never a
member `*Read` with fields removed. Names match the frontend's `lib/api/portals/types.ts`."""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.core.constants import ExternalUserKind
from app.core.portal import UploadKind
from app.core.shipment_constants import MilestoneCode


class PortalUserRead(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    kind: ExternalUserKind
    language: str


class PortalPartyRead(BaseModel):
    id: uuid.UUID
    name: str
    country: str


class PortalWorkspaceRead(BaseModel):
    name: str
    country: str
    logo_url: str | None


class PortalCapabilitiesRead(BaseModel):
    shipments: bool
    orders: bool
    invoices: bool
    purchase_orders: bool
    upload_kinds: list[UploadKind]
    milestone_codes: list[MilestoneCode]


class PortalMeRead(BaseModel):
    """`GET /portal/me`: the outside person, their company, the workspace and what they can do."""

    user: PortalUserRead
    party: PortalPartyRead
    workspace: PortalWorkspaceRead
    capabilities: PortalCapabilitiesRead
