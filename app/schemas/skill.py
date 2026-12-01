"""Skills (procedural memory): versions, eval results, activation (§11.1, §11.3, ADR 0062)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.purser_constants import SkillEvalStatus, SkillStatus
from app.schemas.common import StrictModel

SkillName = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]{1,79}$")
]
ToolName = Annotated[str, StringConstraints(pattern=r"^[a-z_]{2,48}$")]


class SkillExample(StrictModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class SkillVersionCreate(StrictModel):
    prompt_template: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=8000)
    ]
    tool_allowlist: Annotated[list[ToolName], Field(min_length=1, max_length=20)]
    examples: Annotated[list[SkillExample], Field(max_length=20)] = Field(default_factory=list)
    eval_suite_id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_.]{3,80}$")]


class SkillCreate(StrictModel):
    name: SkillName
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    version: SkillVersionCreate


class SkillVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    skill_id: uuid.UUID
    version_no: int
    prompt_template: str
    tool_allowlist: list[str]
    examples: list[dict[str, Any]]
    eval_suite_id: str
    content_hash: str
    status: SkillStatus
    eval_status: SkillEvalStatus
    eval_result: dict[str, Any] | None
    evaluated_at: datetime | None
    activated_at: datetime | None
    created_at: datetime


class SkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    active_version_id: uuid.UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class SkillDetail(SkillRead):
    versions: list[SkillVersionRead]
