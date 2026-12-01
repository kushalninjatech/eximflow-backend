"""Prompt registry: `app/ai/prompts/<task>/<version>.md` with YAML front matter (BUILD_PROMPT §7).

Front matter: `task`, `version`, `output_schema` (a name in `app.ai.schemas.OUTPUT_SCHEMAS`, or
null for chat), `description`. The body is the system prompt; `{{name}}` placeholders are filled
from trusted values only (never from message text). Every prompt carries the SHA-256 of its file,
recorded on each `ai_runs` row, so a run always points at the exact text that produced it.
Changing a prompt means a new version file.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_REQUIRED = ("task", "version", "output_schema", "description")


class PromptError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Prompt:
    task: str
    version: str
    output_schema: str | None
    description: str
    body: str
    content_hash: str

    @property
    def id(self) -> str:
        return self.task

    @property
    def placeholders(self) -> frozenset[str]:
        return frozenset(_PLACEHOLDER.findall(self.body))

    def render(self, variables: Mapping[str, str] | None = None) -> str:
        values = dict(variables or {})
        missing = self.placeholders - values.keys()
        if missing:
            raise PromptError(f"{self.task}/{self.version}: missing variables {sorted(missing)}")
        return _PLACEHOLDER.sub(lambda m: values[m.group(1)], self.body)


def parse_prompt(text: str, *, task: str, version: str) -> Prompt:
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if match is None:
        raise PromptError(f"{task}/{version}: missing YAML front matter")
    meta = yaml.safe_load(match.group(1))
    if not isinstance(meta, dict) or any(k not in meta for k in _REQUIRED):
        raise PromptError(f"{task}/{version}: front matter needs {', '.join(_REQUIRED)}")
    if meta["task"] != task or str(meta["version"]) != version:
        raise PromptError(f"{task}/{version}: front matter names {meta['task']}/{meta['version']}")
    schema = meta["output_schema"]
    return Prompt(
        task=task,
        version=version,
        output_schema=str(schema) if schema is not None else None,
        description=str(meta["description"]),
        body=match.group(2).strip() + "\n",
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )


class PromptRegistry:
    def __init__(self, root: Path = PROMPTS_DIR) -> None:
        self._prompts: dict[tuple[str, str], Prompt] = {}
        for path in sorted(root.glob("*/*.md")):
            prompt = parse_prompt(path.read_text("utf-8"), task=path.parent.name, version=path.stem)
            self._prompts[(prompt.task, prompt.version)] = prompt

    def get(self, task: str, version: str) -> Prompt:
        try:
            return self._prompts[(task, version)]
        except KeyError:
            raise PromptError(f"no prompt {task}/{version}") from None

    def versions(self, task: str) -> list[str]:
        return sorted(v for t, v in self._prompts if t == task)

    def all(self) -> list[Prompt]:
        return list(self._prompts.values())


@lru_cache
def get_prompt_registry() -> PromptRegistry:
    return PromptRegistry()
