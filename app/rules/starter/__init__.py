"""Starter rule packs and check rules, shipped as data (ADR 0032).

Tenants copy these into their own rule packs and check rules (`install-starter`) and edit them
there. Until a tenant has rule packs of its own, the required-documents preview uses these
starters as they are; until it has check rules, document checks do too.
"""

from __future__ import annotations

from functools import cache
from importlib import resources
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.rules.checks.model import CheckRuleSpec
from app.rules.requirements import DependencySpec, PackSnapshot, RuleSpec, pack_problems

STARTER_VERSION = 1


class StarterPack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: Annotated[str, StringConstraints(pattern=r"^(_global|[A-Z]{2,5})$")]
    name: str
    jurisdiction: str
    description: str | None = None
    rules: list[RuleSpec] = Field(default_factory=list)
    dependencies: list[DependencySpec] = Field(default_factory=list)

    def snapshot(self) -> PackSnapshot:
        return PackSnapshot(
            pack_code=self.code,
            jurisdiction=self.jurisdiction,
            version_no=STARTER_VERSION,
            rules=self.rules,
            dependencies=self.dependencies,
        )


class _CheckRuleFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rules: list[CheckRuleSpec]


def _read(name: str) -> object:
    return yaml.safe_load(resources.files(__package__).joinpath(name).read_text("utf-8"))


@cache
def starter_packs() -> tuple[StarterPack, ...]:
    """Every starter pack, ordered by code. Raises if a pack can't be published as shipped."""
    folder = resources.files(__package__).joinpath("packs")
    names = sorted(p.name for p in folder.iterdir() if p.name.endswith(".yaml"))
    packs = tuple(StarterPack.model_validate(_read(f"packs/{n}")) for n in names)
    for pack in packs:
        problems = pack_problems(pack.rules, pack.dependencies)
        if problems:
            raise ValueError(f"starter pack {pack.code}: {problems}")
    return tuple(sorted(packs, key=lambda p: p.code))


def starter_snapshots() -> list[PackSnapshot]:
    return [p.snapshot() for p in starter_packs()]


@cache
def starter_check_rules() -> tuple[CheckRuleSpec, ...]:
    rules = _CheckRuleFile.model_validate(_read("check_rules.yaml")).rules
    keys = [r.rule_key for r in rules]
    if len(keys) != len(set(keys)):
        raise ValueError("starter check rules repeat a rule_key")
    return tuple(rules)
