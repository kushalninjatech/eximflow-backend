"""A small typed state machine for short AI workflows (ADR 0046).

A workflow is a set of named async nodes over one Pydantic state and a routing function per node
that names the next node (or `END`). Code decides every transition; models only work inside
nodes (BUILD_PROMPT §6.1). After each node the state is handed to an optional checkpoint callback,
which the services persist in the workflow's own RLS-protected run row; a worker that dies mid-run
resumes from the last completed node (in-run resume only, ADR 0002). There is no waiting inside a
run: anything that needs a person ends the run (an approval, or fields left for review).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel

END = "__end__"

type Node[S] = Callable[[S], Awaitable[S]]
type Route[S] = Callable[[S], str]
type Checkpoint[S] = Callable[[str, S], Awaitable[None]]


class GraphDefinitionError(ValueError):
    pass


class StepLimitError(RuntimeError):
    """A routing bug sent the run round in circles; the run fails instead of spinning."""


def always(target: str) -> Callable[[object], str]:
    return lambda _state: target


@dataclass(frozen=True, slots=True)
class StateMachine[S: BaseModel]:
    name: str
    start: str
    nodes: Mapping[str, Node[S]]
    routes: Mapping[str, Route[S]]
    max_steps: int = 50

    def __post_init__(self) -> None:
        if self.start not in self.nodes:
            raise GraphDefinitionError(f"{self.name}: unknown start node {self.start!r}")
        missing = set(self.nodes) - set(self.routes)
        if missing:
            raise GraphDefinitionError(f"{self.name}: nodes without a route: {sorted(missing)}")
        unknown = set(self.routes) - set(self.nodes)
        if unknown:
            raise GraphDefinitionError(f"{self.name}: routes for unknown nodes: {sorted(unknown)}")

    def next_after(self, node: str, state: S) -> str:
        target = self.routes[node](state)
        if target != END and target not in self.nodes:
            raise GraphDefinitionError(f"{self.name}: {node} routed to unknown node {target!r}")
        return target

    async def run(
        self,
        state: S,
        *,
        checkpoint: Checkpoint[S] | None = None,
        resume_after: str | None = None,
    ) -> S:
        """Run from `start`, or from the node after `resume_after` (the last checkpointed node)."""
        current = self.start if resume_after is None else self.next_after(resume_after, state)
        steps = 0
        while current != END:
            steps += 1
            if steps > self.max_steps:
                raise StepLimitError(f"{self.name}: more than {self.max_steps} steps")
            state = await self.nodes[current](state)
            if checkpoint is not None:
                await checkpoint(current, state)
            current = self.next_after(current, state)
        return state
