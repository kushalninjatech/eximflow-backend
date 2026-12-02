"""Custom roles, workspace API keys and outbound webhooks (SET-07, SET-18, SET-19; ADR 0145-0147)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.core.access_policy import FieldClass, HiddenField, SensitiveResource
from app.core.constants import Role
from app.core.permissions import Permission
from app.core.platform_constants import (
    MAX_IP_ALLOWLIST,
    MAX_ROTATION_OVERLAP_HOURS,
    MAX_WEBHOOK_EVENT_TYPES,
    WEBHOOK_URL_MAX,
    ApiKeyOutcome,
    ApiKeyState,
    ApiScope,
    WebhookDeliveryStatus,
    WebhookDisabledReason,
    WebhookStatus,
    WebhookTrigger,
)
from app.schemas.common import StrictModel

RoleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

# ---------------------------------------------------------------- custom roles


class HiddenFieldIn(StrictModel):
    field_class: FieldClass
    # None: hide this class everywhere.
    resource: SensitiveResource | None = None

    def rule(self) -> HiddenField:
        return HiddenField(self.field_class, self.resource)


class CustomRoleCreate(StrictModel):
    name: RoleName
    description: Description | None = None
    # `tenant:read` is always included; owner-only powers are refused.
    permissions: Annotated[list[Permission], Field(max_length=len(Permission))] = Field(
        default_factory=list
    )
    hidden_fields: Annotated[list[HiddenFieldIn], Field(max_length=60)] = Field(
        default_factory=list
    )


class CustomRoleUpdate(StrictModel):
    name: RoleName | None = None
    description: Description | None = None
    permissions: Annotated[list[Permission], Field(max_length=len(Permission))] | None = None
    hidden_fields: Annotated[list[HiddenFieldIn], Field(max_length=60)] | None = None

    @model_validator(mode="after")
    def _name_stays(self) -> CustomRoleUpdate:
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name can't be empty.")
        return self


class CatalogueEntry(BaseModel):
    key: str
    label: str


class ResourceEntry(BaseModel):
    key: SensitiveResource
    label: str
    field_classes: list[FieldClass]


class PermissionEntry(BaseModel):
    key: Permission
    label: str
    # False for owner-only powers a custom role can't hold.
    assignable: bool


class AccessCatalogueRead(BaseModel):
    """What a role editor offers (SET-07): permissions, the hideable field classes and where."""

    permissions: list[PermissionEntry]
    field_classes: list[CatalogueEntry]
    resources: list[ResourceEntry]


# ---------------------------------------------------------------- API keys


class ApiKeyCreate(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    scopes: Annotated[list[ApiScope], Field(min_length=1, max_length=len(ApiScope))]
    # The member the key acts for; default: you. The key never does more than that member.
    member_id: uuid.UUID | None = None
    expires_at: datetime | None = None
    ip_allowlist: Annotated[list[str], Field(max_length=MAX_IP_ALLOWLIST)] = Field(
        default_factory=list
    )
    rate_limit_per_minute: Annotated[int, Field(ge=1, le=6000)] | None = None


class ApiKeyUpdate(StrictModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    scopes: Annotated[list[ApiScope], Field(min_length=1, max_length=len(ApiScope))] | None = None
    ip_allowlist: Annotated[list[str], Field(max_length=MAX_IP_ALLOWLIST)] | None = None
    rate_limit_per_minute: Annotated[int, Field(ge=1, le=6000)] | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> ApiKeyUpdate:
        for name in ("name", "scopes", "ip_allowlist"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ApiKeyRotate(StrictModel):
    # How long the old key keeps working; 0 = stop it now.
    overlap_hours: Annotated[int, Field(ge=0, le=MAX_ROTATION_OVERLAP_HOURS)] = 24


class ApiKeyMember(BaseModel):
    id: uuid.UUID
    name: str
    email: str


class ApiKeyRead(BaseModel):
    id: uuid.UUID
    name: str
    # `efk_<key_id>`: enough to recognise the key, never the secret.
    hint: str
    key_id: str
    state: ApiKeyState
    scopes: list[ApiScope]
    member: ApiKeyMember | None
    expires_at: datetime | None
    rotated_from_id: uuid.UUID | None
    rotated_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    last_used_ip: str | None
    ip_allowlist: list[str]
    rate_limit_per_minute: int
    version: int
    created_at: datetime
    created_by: uuid.UUID | None


class ApiKeySecret(ApiKeyRead):
    """Returned once, when a key is created or rotated: `token` is never shown again."""

    token: str


class ApiKeyRequestRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    method: str
    operation: str | None
    path: str
    ip: str | None
    request_id: str | None
    outcome: ApiKeyOutcome


class ApiScopeRead(BaseModel):
    key: ApiScope
    label: str
    # The endpoints (operation ids) this scope opens to a key.
    operations: list[str]


# ---------------------------------------------------------------- webhooks


WebhookUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=8, max_length=WEBHOOK_URL_MAX)
]


class _SubscriptionRole(StrictModel):
    # Payloads are filtered through this role (a fixed role other than owner, or a custom role).
    role: Role | None = None
    custom_role_id: uuid.UUID | None = None

    @field_validator("role")
    @classmethod
    def _not_owner(cls, value: Role | None) -> Role | None:
        if value is Role.OWNER:
            raise ValueError("A subscription can't act as an owner; pick another role.")
        return value


class WebhookSubscriptionCreate(_SubscriptionRole):
    url: WebhookUrl
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = (
        None
    )
    event_types: Annotated[list[str], Field(min_length=1, max_length=MAX_WEBHOOK_EVENT_TYPES)]

    @model_validator(mode="after")
    def _one_role(self) -> WebhookSubscriptionCreate:
        if self.role is not None and self.custom_role_id is not None:
            raise ValueError("Pick a role or a custom role, not both.")
        if self.role is None and self.custom_role_id is None:
            self.role = Role.VIEWER
        return self


class WebhookSubscriptionUpdate(_SubscriptionRole):
    url: WebhookUrl | None = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = (
        None
    )
    event_types: (
        Annotated[list[str], Field(min_length=1, max_length=MAX_WEBHOOK_EVENT_TYPES)] | None
    ) = None

    @model_validator(mode="after")
    def _checks(self) -> WebhookSubscriptionUpdate:
        if self.role is not None and self.custom_role_id is not None:
            raise ValueError("Pick a role or a custom role, not both.")
        for name in ("url", "event_types"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class WebhookRotate(StrictModel):
    # How long the previous secret keeps signing too; 0 = stop at once.
    overlap_hours: Annotated[int, Field(ge=0, le=MAX_ROTATION_OVERLAP_HOURS)] = 24


class RoleRef(BaseModel):
    role: Role | None
    custom_role_id: uuid.UUID | None
    label: str


class WebhookSubscriptionRead(BaseModel):
    id: uuid.UUID
    url: str
    description: str | None
    event_types: list[str]
    acts_as: RoleRef
    status: WebhookStatus
    disabled_reason: WebhookDisabledReason | None
    disabled_at: datetime | None
    consecutive_failures: int
    failing_since: datetime | None
    last_success_at: datetime | None
    last_failure_at: datetime | None
    # `whsec_…` prefix and last 4 characters only.
    secret_hint: str
    previous_secret_expires_at: datetime | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class WebhookSubscriptionSecret(WebhookSubscriptionRead):
    """Returned once, on create and on rotation: `secret` signs every delivery."""

    secret: str


class WebhookAttemptRead(BaseModel):
    attempt_no: int
    created_at: datetime
    succeeded: bool
    status_code: int | None
    duration_ms: int | None
    error: str | None
    response_excerpt: str | None


class WebhookDeliveryRead(BaseModel):
    id: uuid.UUID
    subscription_id: uuid.UUID
    event_id: uuid.UUID
    event_type: str
    source: WebhookTrigger
    status: WebhookDeliveryStatus
    attempts: int
    next_attempt_at: datetime | None
    last_attempt_at: datetime | None
    last_status_code: int | None
    last_error: str | None
    delivered_at: datetime | None
    redelivery_of_id: uuid.UUID | None
    created_at: datetime


class WebhookDeliveryDetail(WebhookDeliveryRead):
    payload: dict[str, Any]
    attempt_log: list[WebhookAttemptRead]


class WebhookEventTypeRead(BaseModel):
    key: str
    label: str
    # What a subscription's role needs to receive it.
    requires: Permission
    sample: dict[str, Any]
