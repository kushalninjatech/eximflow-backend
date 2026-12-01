"""Profile, workspaces, invitations, roles and approval limits (SET-06/07/08, ACC-03/05; ADR 0077)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, Field, field_validator, model_validator

from app.core import copy
from app.core.access_constants import InvitationStatus
from app.core.constants import Role
from app.core.permissions import Permission
from app.core.platform_constants import RoleKind
from app.schemas.auth import HiddenFieldRead
from app.schemas.common import (
    CurrencyCode,
    Decimal4,
    DecimalIn,
    Email,
    PhoneE164,
    ShortText,
    StrictModel,
)


def _time_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(copy.ACCESS["timezone_invalid"].format(value=value)) from exc
    return value


TimeZone = Annotated[str, Field(min_length=1, max_length=64), AfterValidator(_time_zone)]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")]

# ---------------------------------------------------------------- me


class MeUpdate(StrictModel):
    full_name: ShortText | None = None
    phone: PhoneE164 | None = None
    timezone: TimeZone | None = None
    # BCP 47 language tag: "en", "hi", "de-CH".
    language: Language | None = None

    @model_validator(mode="after")
    def _name_stays_set(self) -> MeUpdate:
        if "full_name" in self.model_fields_set and self.full_name is None:
            raise ValueError("full_name can't be empty.")
        return self


class ProfileRead(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    timezone: str | None
    language: str | None
    has_signature: bool


class SignatureRead(BaseModel):
    mime_type: str
    width: int
    height: int
    # Short-lived link to the stored image.
    url: str


class WorkspaceSummary(BaseModel):
    tenant_id: uuid.UUID
    name: str
    slug: str
    # The auth provider's organization id: the frontend switches the active organization to it.
    external_org_id: str | None
    country: str
    role: Role
    is_current: bool


# ---------------------------------------------------------------- invitations


class InvitationCreate(StrictModel):
    email: Email
    role: Role

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class InvitationRead(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    status: InvitationStatus
    expires_at: datetime
    invited_by: uuid.UUID | None
    created_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    # Why the auth provider refused it (a machine code), when status is `failed`.
    delivery_error: str | None = None


# ---------------------------------------------------------------- roles


class PermissionRead(BaseModel):
    key: Permission
    label: str


class RoleRead(BaseModel):
    """A fixed role (`kind` fixed, `role` set) or a custom role (`kind` custom, `id` set; ADR
    0145). `label` is the name to show for either."""

    kind: RoleKind = RoleKind.FIXED
    id: uuid.UUID | None = None
    role: Role | None
    label: str
    description: str
    permissions: list[PermissionRead]
    # Sensitive fields the role hides beyond what its permissions hide (custom roles).
    hidden_fields: list[HiddenFieldRead] = Field(default_factory=list)
    sees_full_bank_details: bool
    member_count: int
    version: int | None = None
    archived_at: datetime | None = None


# ---------------------------------------------------------------- approval limits

LimitAmount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]


class RoleLimit(StrictModel):
    role: Role
    amount: LimitAmount
    currency: CurrencyCode


class RoleLimitRead(BaseModel):
    role: Role
    amount: Decimal4
    currency: str


class MoneyThreshold(StrictModel):
    amount: LimitAmount
    currency: CurrencyCode


class MoneyThresholdRead(BaseModel):
    amount: Decimal4
    currency: str


class ApprovalLimitsUpdate(StrictModel):
    """The whole settings object (PUT): omitted fields are cleared."""

    role_limits: Annotated[list[RoleLimit], Field(max_length=len(Role))] = Field(
        default_factory=list
    )
    # Quotations below this margin can't be sent (ADR 0077). None: no floor.
    margin_floor_pct: Annotated[DecimalIn, Field(ge=-100, le=100, decimal_places=4)] | None = None
    # Payments at or above this need the owner's approval. None: no threshold.
    payment_threshold: MoneyThreshold | None = None

    @model_validator(mode="after")
    def _one_per_role(self) -> ApprovalLimitsUpdate:
        seen: set[Role] = set()
        for limit in self.role_limits:
            if limit.role in seen:
                raise ValueError(copy.ACCESS["role_limit_duplicate"].format(role=limit.role.value))
            if limit.role is Role.OWNER:
                raise ValueError(copy.ACCESS["role_limit_owner"])
            seen.add(limit.role)
        return self


class ApprovalLimitsRead(BaseModel):
    role_limits: list[RoleLimitRead]
    margin_floor_pct: Decimal4 | None
    payment_threshold: MoneyThresholdRead | None
    version: int
    updated_at: datetime | None
