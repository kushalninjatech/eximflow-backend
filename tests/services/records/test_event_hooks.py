"""In-transaction event hooks: only registered types run, each in a savepoint; a failing hook is
swallowed; events a hook appends don't re-enter the hooks."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.event_hooks import HookScope

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)


class FakeSession:
    def __init__(self) -> None:
        self.savepoints = 0
        self.rolled_back = 0

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        self.savepoints += 1
        try:
            yield
        except Exception:
            self.rolled_back += 1
            raise


def _event(type_: str) -> DomainEvent:
    return DomainEvent(
        id=uuid.uuid4(), tenant_id=CTX.tenant_id, type=type_, subject_type="x", actor_type="system"
    )


@pytest.fixture(autouse=True)
def isolated_hooks() -> Iterator[None]:
    saved = dict(event_hooks._hooks)
    event_hooks._hooks.clear()
    yield
    event_hooks._hooks.clear()
    event_hooks._hooks.update(saved)


async def test_only_matching_event_types_reach_a_hook() -> None:
    seen: list[str] = []

    async def hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
        seen.append(event.type)

    event_hooks.register("t", frozenset({"a.done"}), hook)
    session = FakeSession()
    await event_hooks.run(session, CTX, _event("b.done"))  # type: ignore[arg-type]
    await event_hooks.run(session, CTX, _event("a.done"))  # type: ignore[arg-type]
    assert seen == ["a.done"]
    assert session.savepoints == 1


async def test_a_failing_hook_is_rolled_back_and_others_still_run() -> None:
    seen: list[str] = []

    async def bad(*_: Any) -> None:
        raise RuntimeError("bug")

    async def good(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
        seen.append(event.type)

    event_hooks.register("bad", frozenset({"e"}), bad)
    event_hooks.register("good", frozenset({"e"}), good)
    session = FakeSession()
    await event_hooks.run(session, CTX, _event("e"))  # type: ignore[arg-type]
    assert seen == ["e"]
    assert session.rolled_back == 1


async def test_events_appended_by_a_hook_do_not_re_enter() -> None:
    calls = 0

    async def hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
        nonlocal calls
        calls += 1
        await event_hooks.run(session, ctx, _event("e"))  # type: ignore[arg-type]

    event_hooks.register("loop", frozenset({"e"}), hook)
    session = FakeSession()
    await event_hooks.run(session, CTX, _event("e"))  # type: ignore[arg-type]
    assert calls == 1


def test_registration_is_idempotent_by_name() -> None:
    async def hook(*_: Any) -> None:
        return None

    event_hooks.register("n", frozenset({"x"}), hook)
    event_hooks.register("n", frozenset({"y"}), hook)
    assert event_hooks.registered() == frozenset({"n"})
    event_hooks.unregister("n")
    event_hooks.unregister("n")
    assert event_hooks.registered() == frozenset()


def test_scope_builds_repositories_on_the_session() -> None:
    session = FakeSession()
    scope = HookScope(session)  # type: ignore[arg-type]
    assert scope.repo(lambda s: s) is session


def test_the_notification_hook_is_installed_by_the_app() -> None:
    from app.services.notification_rules import HOOK_NAME, RULES, install

    install()
    assert HOOK_NAME in event_hooks.registered()
    types, _ = event_hooks._hooks[HOOK_NAME]
    assert types == frozenset(RULES)
