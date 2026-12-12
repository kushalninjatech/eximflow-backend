"""Skills: versioned procedures for Purser, gated by eval suites (BUILD_PROMPT §11, ADR 0062).

- A version's content (prompt template, tool allow-list, examples, suite) is hashed when stored.
- `evaluate` runs the version's eval suite on a sandbox toolbox (no tenant data, no drafts) and
  stores the result against that hash. It holds no transaction across model calls.
- `activate` refuses a version that hasn't passed its suite, or whose result is for other content;
  the database also refuses an active version that didn't pass (CHECK constraint).
- Activating retires the current version; `rollback` re-activates the most recent earlier version
  that passed its suite.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from app.ai.purser.evals import SUITES, EvalResult, run_suite
from app.ai.purser.language import language_rule, resolve
from app.ai.purser.tools import tool_names
from app.ai.router.router import ModelRouter
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.purser_constants import SkillEvalStatus, SkillStatus
from app.core.tenancy import TenantContext
from app.models.skill import Skill, SkillVersion
from app.repositories.purser import PurserStoreRepositories
from app.schemas.auth import CurrentUser
from app.schemas.skill import (
    SkillCreate,
    SkillDetail,
    SkillRead,
    SkillVersionCreate,
    SkillVersionRead,
)

SUBJECT = "skill"

type StoreScope = Callable[[TenantContext], AbstractAsyncContextManager[PurserStoreRepositories]]


def content_hash(data: SkillVersionCreate) -> str:
    material = {
        "prompt_template": data.prompt_template,
        "tool_allowlist": sorted(set(data.tool_allowlist)),
        "examples": [e.model_dump() for e in data.examples],
        "eval_suite_id": data.eval_suite_id,
    }
    raw = json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def validate_version(data: SkillVersionCreate) -> None:
    unknown = sorted(set(data.tool_allowlist) - tool_names())
    if unknown:
        raise BadRequestError(copy.SKILLS["unknown_tools"].format(tools=", ".join(unknown)))
    if data.eval_suite_id not in SUITES:
        raise BadRequestError(copy.SKILLS["unknown_suite"].format(suite=data.eval_suite_id))


class SkillService:
    def __init__(self, ctx: TenantContext, scope: StoreScope, router: ModelRouter | None) -> None:
        self._ctx = ctx
        self._scope = scope
        self._router = router

    async def create(self, data: SkillCreate) -> SkillDetail:
        validate_version(data.version)
        async with self._scope(self._ctx) as r:
            if await r.skills.by_name(data.name) is not None:
                raise ConflictError(copy.SKILLS["name_taken"])
            skill = await r.skills.add(
                Skill(
                    tenant_id=self._ctx.tenant_id,
                    name=data.name,
                    description=data.description,
                    created_by=self._ctx.actor_id,
                )
            )
            await self._add_version(r, skill, data.version)
            await self._audit(r, skill, AuditAction.CREATE, f"Skill {skill.name} created")
            return await self._detail(r, skill)

    async def add_version(self, skill_id: uuid.UUID, data: SkillVersionCreate) -> SkillVersionRead:
        validate_version(data)
        async with self._scope(self._ctx) as r:
            skill = await self._require(r, skill_id, lock=True)
            version = await self._add_version(r, skill, data)
            return SkillVersionRead.model_validate(version)

    async def list(self) -> builtins.list[SkillRead]:
        async with self._scope(self._ctx) as r:
            return [SkillRead.model_validate(s) for s in await r.skills.all()]

    async def get(self, skill_id: uuid.UUID) -> SkillDetail:
        async with self._scope(self._ctx) as r:
            return await self._detail(r, await self._require(r, skill_id))

    async def evaluate(self, skill_id: uuid.UUID, version_no: int) -> SkillVersionRead:
        async with self._scope(self._ctx) as r:
            skill = await self._require(r, skill_id)
            version = await self._version(r, skill_id, version_no)
            suite = SUITES[version.eval_suite_id]
            tenant = await r.tenants.get(self._ctx.tenant_id)
            skill_text = f"Skill: {skill.name}\n{version.prompt_template}"
            allowlist = list(version.tool_allowlist)
            digest = version.content_hash
        if self._router is None:  # pragma: no cover - wired in deps
            raise ConflictError(copy.SKILLS["eval_required"])
        result: EvalResult = await run_suite(
            self._router,
            self._ctx,
            suite,
            content_hash=digest,
            skill_text=skill_text,
            tool_allowlist=allowlist,
            prompt_vars={
                "company_name": tenant.name if tenant else "Sandbox Exports",
                "today": clock.now().date().isoformat(),
                "time_zone": "UTC",
                "user_name": "Skill evaluation",
                "user_role": "owner",
                "memories": "(none yet)",
                "language_rule": language_rule(resolve(None, None, "en")),
            },
        )
        async with self._scope(self._ctx) as r:
            version = await self._version(r, skill_id, version_no, lock=True)
            version.eval_status = (
                SkillEvalStatus.PASSED if result.passed else SkillEvalStatus.FAILED
            ).value
            version.eval_result = result.model_dump(mode="json")
            version.evaluated_at = clock.now()
            await r.skill_versions.flush()
            skill = await self._require(r, skill_id)
            await self._audit(
                r,
                skill,
                AuditAction.UPDATE,
                f"Skill {skill.name} v{version_no} evals: {version.eval_status}",
            )
            return SkillVersionRead.model_validate(version)

    async def activate(
        self, skill_id: uuid.UUID, version_no: int, actor: CurrentUser
    ) -> SkillDetail:
        async with self._scope(self._ctx) as r:
            skill = await self._require(r, skill_id, lock=True)
            version = await self._version(r, skill_id, version_no, lock=True)
            if version.status == SkillStatus.ACTIVE.value:
                raise ConflictError(copy.SKILLS["already_active"])
            self._check_gate(version)
            await self._switch(r, skill, version, actor)
            await self._audit(
                r,
                skill,
                AuditAction.UPDATE,
                copy.SKILLS["activated"].format(name=skill.name, version=version_no),
            )
            return await self._detail(r, skill)

    async def rollback(self, skill_id: uuid.UUID, actor: CurrentUser) -> SkillDetail:
        async with self._scope(self._ctx) as r:
            skill = await self._require(r, skill_id, lock=True)
            versions = await r.skill_versions.for_skill(skill.id)
            current = next((v for v in versions if v.id == skill.active_version_id), None)
            ceiling = (
                current.version_no
                if current
                else max((v.version_no for v in versions), default=0) + 1
            )
            previous = next(
                (
                    v
                    for v in sorted(versions, key=lambda v: v.version_no, reverse=True)
                    if v.version_no < ceiling and _gate_ok(v)
                ),
                None,
            )
            if previous is None:
                raise ConflictError(copy.SKILLS["no_previous"])
            await self._switch(r, skill, previous, actor)
            await self._audit(
                r,
                skill,
                AuditAction.UPDATE,
                copy.SKILLS["rolled_back"].format(name=skill.name, version=previous.version_no),
            )
            return await self._detail(r, skill)

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _check_gate(version: SkillVersion) -> None:
        if version.eval_status != SkillEvalStatus.PASSED.value or not version.eval_result:
            raise ConflictError(copy.SKILLS["eval_required"])
        if version.eval_result.get("content_hash") != version.content_hash:
            raise ConflictError(copy.SKILLS["eval_stale"])

    async def _switch(
        self,
        r: PurserStoreRepositories,
        skill: Skill,
        version: SkillVersion,
        actor: CurrentUser,
    ) -> None:
        for other in await r.skill_versions.for_skill(skill.id):
            if other.status == SkillStatus.ACTIVE.value and other.id != version.id:
                other.status = SkillStatus.RETIRED.value
        await r.skill_versions.flush()
        version.status = SkillStatus.ACTIVE.value
        version.activated_at = clock.now()
        version.activated_by = actor.user_id
        skill.active_version_id = version.id
        skill.version += 1
        skill.updated_by = actor.user_id
        await r.skill_versions.flush()

    async def _add_version(
        self, r: PurserStoreRepositories, skill: Skill, data: SkillVersionCreate
    ) -> SkillVersion:
        return await r.skill_versions.add(
            SkillVersion(
                tenant_id=self._ctx.tenant_id,
                skill_id=skill.id,
                version_no=await r.skill_versions.next_version_no(skill.id),
                prompt_template=data.prompt_template,
                tool_allowlist=sorted(set(data.tool_allowlist)),
                examples=[e.model_dump() for e in data.examples],
                eval_suite_id=data.eval_suite_id,
                content_hash=content_hash(data),
                status=SkillStatus.DRAFT.value,
                eval_status=SkillEvalStatus.NOT_RUN.value,
                created_by=self._ctx.actor_id,
            )
        )

    async def _require(
        self, r: PurserStoreRepositories, skill_id: uuid.UUID, *, lock: bool = False
    ) -> Skill:
        skill = await (r.skills.get_for_update(skill_id) if lock else r.skills.get(skill_id))
        if skill is None:
            raise NotFoundError(copy.SKILLS["not_found"])
        return skill

    async def _version(
        self,
        r: PurserStoreRepositories,
        skill_id: uuid.UUID,
        version_no: int,
        *,
        lock: bool = False,
    ) -> SkillVersion:
        version = await r.skill_versions.get_for_skill(skill_id, version_no, lock=lock)
        if version is None:
            raise NotFoundError(copy.SKILLS["version_not_found"])
        return version

    async def _detail(self, r: PurserStoreRepositories, skill: Skill) -> SkillDetail:
        await r.skills.refresh(skill)
        versions = await r.skill_versions.for_skill(skill.id)
        return SkillDetail.model_validate(
            {
                **SkillRead.model_validate(skill).model_dump(),
                "versions": [SkillVersionRead.model_validate(v) for v in versions],
            }
        )

    async def _audit(
        self, r: PurserStoreRepositories, skill: Skill, action: AuditAction, summary: str
    ) -> None:
        await r.audit.record(
            self._ctx, action=action, subject_type=SUBJECT, subject_id=skill.id, summary=summary
        )
        await r.events.append(
            self._ctx,
            type=f"skill.{action.value}",
            subject_type=SUBJECT,
            subject_id=skill.id,
            payload={"line": summary},
        )


def _gate_ok(version: SkillVersion) -> bool:
    return (
        version.eval_status == SkillEvalStatus.PASSED.value
        and bool(version.eval_result)
        and version.eval_result is not None
        and version.eval_result.get("content_hash") == version.content_hash
    )
