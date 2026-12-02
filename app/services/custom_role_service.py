"""Custom roles (SET-07, ADR 0145): a named set of permissions plus hidden fields, on top of the
seven fixed roles.

Rules that keep access safe:
- nobody creates, edits or assigns a role that can do or see more than they can (`is_within`);
- owner-only powers (workspace export and deletion) are never part of a role;
- owners never get a custom role, so a workspace always has someone with full access;
- you can't take `members:manage` away from yourself through a role (self-lockout);
- a role in use (members, webhook subscriptions) can't be archived.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.access_policy import (
    RESOURCE_CLASSES,
    AccessPolicy,
    FieldClass,
    HiddenField,
    SensitiveResource,
    custom_role_policy,
    parse_rules,
    rules_json,
    valid_rule,
)
from app.core.constants import AuditAction, Role
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.platform_constants import (
    ALWAYS_GRANTED,
    ASSIGNABLE_PERMISSIONS,
    MAX_CUSTOM_ROLES,
    OWNER_ONLY_PERMISSIONS,
    RoleKind,
)
from app.core.tenancy import TenantContext
from app.models.platform_access import CustomRole
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.platform_access import CustomRoleRepository
from app.schemas.access import PermissionRead, RoleRead
from app.schemas.auth import CurrentUser, HiddenFieldRead
from app.schemas.platform_access import (
    AccessCatalogueRead,
    CatalogueEntry,
    CustomRoleCreate,
    CustomRoleUpdate,
    PermissionEntry,
    ResourceEntry,
)

SUBJECT = "custom_role"


def role_read(role: CustomRole, member_count: int = 0) -> RoleRead:
    policy = custom_role_policy(role.permissions, role.hidden_fields)
    return RoleRead(
        kind=RoleKind.CUSTOM,
        id=role.id,
        role=None,
        label=role.name,
        description=role.description or "",
        permissions=[
            PermissionRead(key=p, label=copy.PERMISSION_LABELS[p.value])
            for p in sorted(policy.permissions, key=lambda p: p.value)
        ],
        hidden_fields=[HiddenFieldRead.of(r) for r in sorted(parse_rules(role.hidden_fields))],
        sees_full_bank_details=policy.sees(FieldClass.BANK, SensitiveResource.BANK_ACCOUNT),
        member_count=member_count,
        version=role.version,
        archived_at=role.archived_at,
    )


def catalogue() -> AccessCatalogueRead:
    return AccessCatalogueRead(
        permissions=[
            PermissionEntry(
                key=p,
                label=copy.PERMISSION_LABELS[p.value],
                assignable=p in ASSIGNABLE_PERMISSIONS,
            )
            for p in sorted(Permission, key=lambda p: p.value)
        ],
        field_classes=[
            CatalogueEntry(key=c.value, label=copy.FIELD_CLASS_LABELS[c.value]) for c in FieldClass
        ],
        resources=[
            ResourceEntry(
                key=r,
                label=copy.SENSITIVE_RESOURCE_LABELS[r.value],
                field_classes=[c for c in FieldClass if c in RESOURCE_CLASSES[r]],
            )
            for r in SensitiveResource
        ],
    )


class CustomRoleService:
    def __init__(
        self,
        ctx: TenantContext,
        roles: CustomRoleRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._roles = roles
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------ reads

    async def custom_roles(self, *, include_archived: bool = False) -> builtins.list[RoleRead]:
        counts = await self._roles.member_counts()
        return [
            role_read(r, counts.get(r.id, 0))
            for r in await self._roles.search(include_archived=include_archived)
        ]

    async def get(self, role_id: uuid.UUID) -> RoleRead:
        role = await self._require(role_id)
        counts = await self._roles.member_counts()
        return role_read(role, counts.get(role.id, 0))

    # ------------------------------------------------------------ writes

    async def create(self, current: CurrentUser, data: CustomRoleCreate) -> RoleRead:
        if await self._roles.count_live() >= MAX_CUSTOM_ROLES:
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_limit"].format(limit=MAX_CUSTOM_ROLES),
                details={"code": "role_limit"},
            )
        await self._check_name(data.name, exclude=None)
        permissions = _permissions(data.permissions)
        rules = _rules(data.hidden_fields)
        _ensure_within(AccessPolicy.build(permissions, rules), current)
        role = await self._roles.add(
            CustomRole(
                tenant_id=self._ctx.tenant_id,
                name=data.name,
                description=data.description,
                permissions=sorted(p.value for p in permissions),
                hidden_fields=rules_json(rules),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            role,
            AuditAction.CREATE,
            copy.PLATFORM_ACCESS["role_created"].format(name=role.name),
            "custom_role.created",
            {"name": role.name, "permissions": role.permissions},
        )
        return role_read(role)

    async def update(
        self,
        current: CurrentUser,
        role_id: uuid.UUID,
        data: CustomRoleUpdate,
        *,
        expected_version: int,
    ) -> RoleRead:
        role = await self._require(role_id, lock=True)
        ensure_version(expected_version, role.version)
        if role.archived_at is not None:
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_archived"], details={"code": "role_archived"}
            )
        # Nobody edits a role that already does or sees more than they do.
        _ensure_within(custom_role_policy(role.permissions, role.hidden_fields), current)
        before = _snapshot(role)
        changes = data.model_dump(exclude_unset=True)
        if "name" in changes:
            await self._check_name(changes["name"], exclude=role.id)
            role.name = changes["name"]
        if "description" in changes:
            role.description = changes["description"]
        if data.permissions is not None:
            role.permissions = sorted(p.value for p in _permissions(data.permissions))
        if data.hidden_fields is not None:
            role.hidden_fields = rules_json(_rules(data.hidden_fields))
        policy = custom_role_policy(role.permissions, role.hidden_fields)
        _ensure_within(policy, current)
        if (
            current.custom_role_id == role.id
            and Permission.MEMBERS_MANAGE not in policy.permissions
        ):
            raise ConflictError(
                copy.PLATFORM_ACCESS["self_lockout"], details={"code": "self_lockout"}
            )
        diff = changes_between(before, _snapshot(role))
        if diff:
            role.version += 1
            role.updated_by = self._ctx.actor_id
            await self._roles.flush()
            await self._log(
                role,
                AuditAction.UPDATE,
                copy.PLATFORM_ACCESS["role_updated"].format(name=role.name),
                "custom_role.updated",
                {"fields": sorted(diff)},
                changes=diff,
            )
        await self._roles.refresh(role)
        counts = await self._roles.member_counts()
        return role_read(role, counts.get(role.id, 0))

    async def archive(self, current: CurrentUser, role_id: uuid.UUID) -> RoleRead:
        role = await self._require(role_id, lock=True)
        if role.archived_at is not None:
            return role_read(role)
        _ensure_within(custom_role_policy(role.permissions, role.hidden_fields), current)
        used = await self._roles.dependents(role.id)
        if any(used.values()):
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_in_use"].format(
                    members=used["members"], hooks=used["webhook_subscriptions"]
                ),
                details={"code": "has_dependents", "dependents": used},
            )
        role.archived_at = clock.now()
        role.updated_by = self._ctx.actor_id
        role.version += 1
        await self._roles.flush()
        await self._log(
            role,
            AuditAction.ARCHIVE,
            copy.PLATFORM_ACCESS["role_archived_log"].format(name=role.name),
            "custom_role.archived",
            {"name": role.name},
        )
        return role_read(role)

    # ------------------------------------------------------------ assignment (members)

    async def assignable(
        self, current: CurrentUser, role_id: uuid.UUID
    ) -> tuple[CustomRole, AccessPolicy]:
        """The role a member may be given by `current` (404 when gone, 409 archived, 403 when it
        reaches beyond the person assigning it)."""
        role = await self._roles.get(role_id)
        if role is None:
            raise UnprocessableError(
                copy.PLATFORM_ACCESS["role_not_found"], details={"code": "role_not_found"}
            )
        if role.archived_at is not None:
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_archived"], details={"code": "role_archived"}
            )
        policy = custom_role_policy(role.permissions, role.hidden_fields)
        _ensure_within(policy, current)
        return role, policy

    # ------------------------------------------------------------ helpers

    async def _require(self, role_id: uuid.UUID, *, lock: bool = False) -> CustomRole:
        role = await (self._roles.get_locked(role_id) if lock else self._roles.get(role_id))
        if role is None:
            raise NotFoundError(copy.PLATFORM_ACCESS["role_not_found"])
        return role

    async def _check_name(self, name: str, *, exclude: uuid.UUID | None) -> None:
        if name.strip().lower() in {r.value for r in Role} | {
            copy.ROLE_LABELS[r.value].lower() for r in Role
        }:
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_name_taken"].format(name=name),
                details={"code": "role_name_taken"},
            )
        found = await self._roles.by_name(name)
        if found is not None and found.id != exclude:
            raise ConflictError(
                copy.PLATFORM_ACCESS["role_name_taken"].format(name=name),
                details={"code": "role_name_taken"},
            )

    async def _log(
        self,
        role: CustomRole,
        action: AuditAction,
        summary: str,
        event: str,
        payload: dict[str, Any],
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=role.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx, type=event, subject_type=SUBJECT, subject_id=role.id, payload=payload
        )


def _permissions(values: builtins.list[Permission]) -> frozenset[Permission]:
    refused = sorted(set(values) & OWNER_ONLY_PERMISSIONS)
    if refused:
        raise UnprocessableError(
            copy.PLATFORM_ACCESS["role_permission_owner_only"].format(
                permission=copy.PERMISSION_LABELS[refused[0].value]
            ),
            details={"code": "owner_only_permission", "field": "permissions"},
        )
    return frozenset(values) | ALWAYS_GRANTED


def _rules(values: builtins.list[Any]) -> frozenset[HiddenField]:
    rules: set[HiddenField] = set()
    for value in values:
        rule = value.rule()
        if not valid_rule(rule):
            assert rule.resource is not None
            raise UnprocessableError(
                copy.PLATFORM_ACCESS["role_rule_invalid"].format(
                    field_class=copy.FIELD_CLASS_LABELS[rule.field_class.value],
                    resource=copy.SENSITIVE_RESOURCE_LABELS[rule.resource.value],
                ),
                details={"code": "invalid_hidden_field", "field": "hidden_fields"},
            )
        rules.add(rule)
    # A class hidden everywhere makes its per-resource rules redundant.
    everywhere = {r.field_class for r in rules if r.resource is None}
    return frozenset(r for r in rules if r.resource is None or r.field_class not in everywhere)


def _ensure_within(policy: AccessPolicy, current: CurrentUser) -> None:
    if not policy.is_within(current.policy):
        raise PermissionDeniedError(
            copy.PLATFORM_ACCESS["role_wider_than_you"], details={"code": "role_wider_than_you"}
        )


def _snapshot(role: CustomRole) -> dict[str, Any]:
    return {
        "name": role.name,
        "description": role.description,
        "permissions": sorted(role.permissions),
        "hidden_fields": rules_json(parse_rules(role.hidden_fields)),
    }
