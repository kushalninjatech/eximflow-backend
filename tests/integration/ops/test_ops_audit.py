"""Operator grants and revocations from the command line (#168 AC3): one `ops_audit` row each in
the same transaction; a refused grant writes nothing; a revoked operator is refused at once."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import system_session
from app.models.platform_ops import OpsAudit, PlatformOperator
from app.repositories.platform_ops import PlatformOpsRepository
from app.services.platform_ops_service import PlatformOpsService
from scripts import ops_operators
from tests.integration.ops.conftest import PersonFactory

ME = "/ops/v1/me"


async def _rows(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> tuple[int, int]:
    async with system_session(sessions) as s:
        audits = (
            await s.execute(
                select(func.count()).select_from(OpsAudit).where(OpsAudit.target_id == str(user_id))
            )
        ).scalar_one()
        grants = (
            await s.execute(
                select(func.count())
                .select_from(PlatformOperator)
                .where(PlatformOperator.user_id == user_id)
            )
        ).scalar_one()
    return int(audits), int(grants)


async def test_ac3_grant_and_revoke_write_ops_audit(
    api_sessions: async_sessionmaker[AsyncSession],
    make_person: PersonFactory,
    ops_service: PlatformOpsService,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person = await make_person()
    argv = ["grant", person.email, "--role", "reviewer", "--note", "Synthetic on-call"]
    assert await ops_operators.main(argv, sessions=api_sessions) == 0
    assert person.email in capsys.readouterr().out

    [granted] = await ops_service.audit_for_user(person.user_id)
    assert granted.actor_label == "cli"
    assert granted.actor_user_id is None
    assert granted.action == "operator.granted"
    assert (granted.target_type, granted.target_id) == ("user", str(person.user_id))
    assert granted.details == {"role": "reviewer"}
    assert granted.at is not None
    [listed] = [o for o in await ops_service.list_operators() if o.user_id == person.user_id]
    assert listed.role == "reviewer"
    assert listed.note == "Synthetic on-call"

    # A second grant for an active operator: exit 1, no second row, no audit row.
    assert (
        await ops_operators.main(
            ["grant", person.email, "--role", "operator"], sessions=api_sessions
        )
        == 1
    )
    assert "already a platform operator" in capsys.readouterr().err
    assert await _rows(api_sessions, person.user_id) == (1, 1)

    assert await ops_operators.main(["revoke", person.email], sessions=api_sessions) == 0
    audits = await ops_service.audit_for_user(person.user_id)
    assert [a.action for a in audits] == ["operator.granted", "operator.revoked"]
    revoked = audits[1]
    assert (revoked.actor_label, revoked.actor_user_id) == ("cli", None)
    assert revoked.details == {"role": "reviewer"}
    # Revoking again: exit 1, nothing written.
    assert await ops_operators.main(["revoke", person.email], sessions=api_sessions) == 1
    assert await _rows(api_sessions, person.user_id) == (2, 1)

    # Granted again later: a new row (the revoked one stays as history).
    assert (
        await ops_operators.main(
            ["grant", person.email, "--role", "operator"], sessions=api_sessions
        )
        == 0
    )
    assert await _rows(api_sessions, person.user_id) == (3, 2)
    assert await ops_operators.main(["list", "--all"], sessions=api_sessions) == 0
    out = capsys.readouterr().out
    assert out.count(str(person.user_id)) >= 2


async def test_ac3_unknown_email_exits_2_and_writes_nothing(
    api_sessions: async_sessionmaker[AsyncSession], capsys: pytest.CaptureFixture[str]
) -> None:
    async with system_session(api_sessions) as s:
        before = (await s.execute(select(func.count()).select_from(OpsAudit))).scalar_one()
    for argv in (
        ["grant", "nobody@example.test", "--role", "operator"],
        ["revoke", "nobody@example.test"],
    ):
        assert await ops_operators.main(argv, sessions=api_sessions) == 2
        assert (
            "No such user: they must sign in once (Clerk creates the user)"
            in capsys.readouterr().err
        )
    async with system_session(api_sessions) as s:
        after = (await s.execute(select(func.count()).select_from(OpsAudit))).scalar_one()
    assert after == before


async def test_ac3_revoked_operator_is_refused(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    person = await make_person()
    assert (
        await ops_operators.main(
            ["grant", person.email, "--role", "operator"], sessions=api_sessions
        )
        == 0
    )
    assert (await client.get(ME, headers=person.headers(staff_org))).status_code == 200
    assert await ops_operators.main(["revoke", person.email], sessions=api_sessions) == 0
    r = await client.get(ME, headers=person.headers(staff_org))
    assert r.status_code == 403
    assert r.json()["details"] == {"code": "operator_only"}


async def test_concurrent_duplicate_grant_is_already_an_operator(
    api_sessions: async_sessionmaker[AsyncSession],
    make_person: PersonFactory,
    ops_service: PlatformOpsService,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The race the row lock can't see (no active row yet in either transaction): the partial
    unique index refuses the second insert, which answers exit 1 like a plain duplicate."""
    person = await make_person()
    # Simulate losing the race: the pre-check sees no active row, then the insert collides with
    # the row another grant committed meanwhile.
    real = PlatformOpsRepository.active_operator_for_update

    async def blind(self: PlatformOpsRepository, user_id: uuid.UUID) -> None:
        return None

    assert (
        await ops_operators.main(
            ["grant", person.email, "--role", "operator"], sessions=api_sessions
        )
        == 0
    )
    monkeypatch.setattr(PlatformOpsRepository, "active_operator_for_update", blind)
    argv = ["grant", person.email, "--role", "reviewer"]
    assert await ops_operators.main(argv, sessions=api_sessions) == 1
    assert "already a platform operator" in capsys.readouterr().err
    monkeypatch.setattr(PlatformOpsRepository, "active_operator_for_update", real)
    assert await _rows(api_sessions, person.user_id) == (1, 1)

    # And two real grants at once: exactly one wins, whichever check refuses the other.
    other = await make_person()
    results = await asyncio.gather(
        *(
            ops_operators.main(["grant", other.email, "--role", "operator"], sessions=api_sessions)
            for _ in range(2)
        )
    )
    assert sorted(results) == [0, 1]
    assert await _rows(api_sessions, other.user_id) == (1, 1)
