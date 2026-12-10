"""AI credits at 0 and the runaway cap (#709, ADR 0702, ADR 0760 §5).

- `pause` mode (the workspace's effective credit policy): at 0 every metered AI feature answers
  409 `ai_feature_disabled` with reason `credits_exhausted`, members who manage settings are told,
  manual paths keep working and a top-up lifts the pause on the next request.
- `continue_and_alert` (the default): AI keeps working at 0, usage past 0 is `unfunded`, members
  see nothing and the support inbox gets one email per exhaustion (`armed_at`).
- The runaway cap, always on: this cycle's usage (charged + unfunded) at `runaway_multiple x
  max(grant, credited)` refuses with `credits_cap_reached`; off with no grant and no credits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from app.core import clock
from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import Meter
from app.core.constants import Role
from app.core.record_constants import SUPPORT_EMAIL_KIND
from app.db.session import tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.models.ai_credits import AICreditAccount
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from app.repositories.ai_credits import AICreditRepository
from app.services.ai_credit_service import cap_alert_key, exhausted_alert_key
from tests.integration.ai_credits.support import (
    account,
    credit,
    credit_events,
    entries,
    grant,
    notifications,
    sys_ctx,
)
from tests.integration.ai_usage.support import new_key, record, sql
from tests.integration.conftest import Workspace

D = Decimal
API = "/api/v1"
PURSER = f"{API}/purser/conversations"
DRAFTS = f"{API}/ai/drafts"
FEATURES = f"{API}/ai/features"
PARTIES = f"{API}/parties"
DRAFT_BODY = {"kind": "contact", "source": {"text": "Anna Weber"}}
QUESTIONS = Meter.ASSISTANT_QUESTIONS  # 2 credits each


async def set_policy(ws: Workspace, **fields: Any) -> None:
    """The workspace's override, as `PUT /ops/v1/workspaces/{id}/credits/policy` would."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        repo = AICreditPolicyRepository(s)
        row = await repo.override(lock=True)
        if row is None:
            row = AICreditPolicyOverride(tenant_id=ws.tenant_id)
        for name, value in fields.items():
            setattr(row, name, value)
        await repo.upsert(row)


async def pause_mode(ws: Workspace) -> None:
    await set_policy(ws, at_zero="pause")


async def use_up(ws: Workspace, credits: int = 2) -> None:
    """Grant `credits` and spend them all on Purser questions (2 credits each)."""
    await grant(ws, credits)
    await record(ws, QUESTIONS, credits // 2, new_key(QUESTIONS), feature="purser")
    row = await account(ws)
    assert row is not None
    assert row.balance == 0


def refused(r: httpx.Response, feature: str, reason: str) -> dict[str, Any]:
    assert r.status_code == 409, r.text
    body: dict[str, Any] = r.json()
    assert body["details"] == {"code": "ai_feature_disabled", "feature": feature, "reason": reason}
    return body


async def support_mails(ws: Workspace) -> list[Any]:
    return await sql(
        ws,
        "SELECT payload, idempotency_key, subject_type FROM outbox WHERE kind = :k"
        " ORDER BY created_at",
        k=SUPPORT_EMAIL_KIND,
    )


def feature(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(f for f in body["features"] if f["key"] == key)


# ---------------------------------------------------------------- AC2 pause mode at 0


async def test_ai_endpoint_409_credits_exhausted(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    await use_up(ws)
    body = refused(
        await client.post(PURSER, json={}, headers=ws.headers()), "purser", "credits_exhausted"
    )
    assert "paused: this month's AI credits are used up." in body["detail"]
    drafts = refused(
        await client.post(DRAFTS, json=DRAFT_BODY, headers=ws.headers()),
        "form_drafts",
        "credits_exhausted",
    )
    assert drafts["detail"].startswith(
        "Draft with AI is paused: this month's AI credits are used up. "
    )
    # Nothing went to the support inbox: the members are told instead (pause mode).
    assert await support_mails(ws) == []


async def test_features_overview_shows_reason(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    await use_up(ws)
    r = await client.get(FEATURES, headers=ws.headers())
    assert r.status_code == 200, r.text
    purser = feature(r.json(), "purser")
    assert (purser["enabled"], purser["mode"], purser["reason"]) == (
        False,
        "off",
        "credits_exhausted",
    )
    assert purser["reason_label"] == "Paused: AI credits used up"
    assert purser["workspace_enabled"] is True
    # A feature no meter pauses carries on.
    assert feature(r.json(), "follow_ups")["reason"] == "on"


async def test_pause_mode_tells_settings_managers(ws: Workspace) -> None:
    await pause_mode(ws)
    await ws.add_member(Role.ADMIN)
    await grant(ws, 10)
    await record(ws, QUESTIONS, 4, new_key(QUESTIONS), feature="purser")  # 2 left: low
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # 0 left: used up
    titles = sorted(n.title for n in await notifications(ws))
    # Owner + admin, once each, for low and for used up.
    assert len([t for t in titles if t == "AI credits: used up"]) == 2
    assert len(titles) == 4
    assert await support_mails(ws) == []


# ---------------------------------------------------------------- AC3 manual twins and lift


async def test_manual_paths_unaffected(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    await use_up(ws)
    party = {"legal_name": "Paused Synthetic GmbH", "roles": ["customer"], "country": "DE"}
    r = await client.post(PARTIES, json=party, headers=ws.headers())
    assert r.status_code == 201, r.text
    assert (await client.get(FEATURES, headers=ws.headers())).status_code == 200
    assert (await client.get(PURSER, headers=ws.headers())).status_code == 200


async def test_top_up_lifts_pause_immediately(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    await use_up(ws)
    refused(await client.post(PURSER, json={}, headers=ws.headers()), "purser", "credits_exhausted")
    await credit(ws, CreditEntryKind.TOP_UP, 100, reason="Asked for more")
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    features = (await client.get(FEATURES, headers=ws.headers())).json()
    assert feature(features, "purser")["reason"] == "on"


# ---------------------------------------------------------------- AC4 not metered, free


async def test_no_account_never_paused(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_policy(ws, at_zero="pause", monthly_grant=D(0), runaway_multiple=D(1))
    await record(ws, QUESTIONS, 50, new_key(QUESTIONS), feature="purser")
    assert await account(ws) is None
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    assert feature((await client.get(FEATURES, headers=ws.headers())).json(), "purser")[
        "reason"
    ] == ("on")


async def test_onboarding_import_not_paused(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    await use_up(ws)
    features = (await client.get(FEATURES, headers=ws.headers())).json()
    onboarding = feature(features, "onboarding_import")
    assert onboarding["reason"] not in ("credits_exhausted", "credits_cap_reached")
    # Its usage is free (#706): recorded, never debited.
    pages = Meter.DOCUMENT_PAGES_READ
    await record(ws, pages, 3, new_key(pages), feature="onboarding_import")
    assert len(await entries(ws, CreditEntryKind.USAGE)) == 1


# ---------------------------------------------------------------- continue mode (default)


async def test_continue_mode_keeps_ai_and_alerts_support_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await ws.add_member(Role.ADMIN)
    await use_up(ws)
    # AI keeps working at 0; more usage is recorded as unfunded (the balance stays 0).
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    await record(ws, QUESTIONS, 3, new_key(QUESTIONS), feature="purser")
    usage = await entries(ws, CreditEntryKind.USAGE)
    assert [u.unfunded for u in usage] == [D(0), D(6)]
    assert feature((await client.get(FEATURES, headers=ws.headers())).json(), "purser")[
        "reason"
    ] == ("on")
    # Members see nothing; the support inbox gets one email for this exhaustion.
    assert await notifications(ws) == []
    [(payload, key, subject_type)] = await support_mails(ws)
    [exhausted] = [e for e in await credit_events(ws) if e.type == "ai_credits.exhausted"]
    row = await account(ws)
    assert row is not None
    assert key == exhausted_alert_key(row.id, _at(exhausted.payload["armed_at"]))
    assert subject_type == "ai_credit_account"
    assert payload["subject"].startswith("AI credits used up: ")
    for expected in (str(ws.tenant_id), "/ops/credits", "unfunded"):
        assert expected in payload["body_text"]
    assert "agent" not in payload["body_text"].lower()

    # A top-up re-arms it: the next exhaustion is a new email (new `armed_at`).
    await credit(ws, CreditEntryKind.TOP_UP, 4, reason="Asked for more")
    await record(ws, QUESTIONS, 2, new_key(QUESTIONS), feature="purser")  # 0 again
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # still 0: no email
    mails = await support_mails(ws)
    assert len(mails) == 2
    assert mails[0][1] != mails[1][1]
    # Only the top-up was told to the members, never the exhaustion.
    assert {n.title for n in await notifications(ws)} == {"AI credits: credits added"}


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ---------------------------------------------------------------- runaway cap


async def test_runaway_cap_refuses_in_continue_mode(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # No monthly grant: the cap is 2 x the 10 credits this cycle = 20.
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(2))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 9, new_key(QUESTIONS), feature="purser")  # 18: 10 + 8 unfunded
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # 20: at the cap
    body = refused(
        await client.post(PURSER, json={}, headers=ws.headers()), "purser", "credits_cap_reached"
    )
    assert "safety limit" in body["detail"]
    features = (await client.get(FEATURES, headers=ws.headers())).json()
    assert feature(features, "purser")["reason"] == "credits_cap_reached"
    # Manual work carries on.
    party = {"legal_name": "Capped Synthetic GmbH", "roles": ["customer"], "country": "DE"}
    assert (await client.post(PARTIES, json=party, headers=ws.headers())).status_code == 201
    # More credits raise the base: 2 x 30 = 60 > 20.
    await credit(ws, CreditEntryKind.TOP_UP, 20, reason="Asked for more")
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201


async def test_runaway_cap_from_policy_multiple(client: httpx.AsyncClient, ws: Workspace) -> None:
    # The default grant (1,500) is the base: 1 x 1,500.
    await set_policy(ws, runaway_multiple=D(1))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 749, new_key(QUESTIONS), feature="purser")  # 1,498
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # 1,500
    refused(
        await client.post(PURSER, json={}, headers=ws.headers()), "purser", "credits_cap_reached"
    )
    # An operator raises the multiple: lifted on the next request.
    await set_policy(ws, runaway_multiple=D(5))
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201


async def test_cap_off_without_grant_or_credits(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(1))
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await AICreditRepository(s).add_account(
            AICreditAccount(
                tenant_id=ws.tenant_id, cycle_started_at=datetime(2026, 1, 1, tzinfo=UTC)
            )
        )
    await record(ws, QUESTIONS, 100, new_key(QUESTIONS), feature="purser")  # all unfunded
    row = await account(ws)
    assert row is not None
    assert (row.balance, row.cycle_credited) == (0, 0)
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201


# ---------------------------------------------------------------- AC6 / AC7


async def test_a_exhausted_does_not_pause_b(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await pause_mode(ws)
    await pause_mode(other_ws)
    await use_up(ws)
    await grant(other_ws, 100)
    refused(await client.post(PURSER, json={}, headers=ws.headers()), "purser", "credits_exhausted")
    theirs = await client.post(PURSER, json={}, headers=other_ws.headers())
    assert theirs.status_code == 201, theirs.text
    # A's member still can't see B's conversation (no leak through the pause path).
    r = await client.get(f"{PURSER}/{theirs.json()['id']}", headers=ws.headers())
    assert r.status_code == 404
    features = (await client.get(FEATURES, headers=other_ws.headers())).json()
    assert feature(features, "purser")["reason"] == "on"


async def test_permission_checked_before_credits(client: httpx.AsyncClient, ws: Workspace) -> None:
    await pause_mode(ws)
    await use_up(ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(DRAFTS, json=DRAFT_BODY, headers=viewer)
    assert r.status_code == 403, r.text
    refused(
        await client.post(DRAFTS, json=DRAFT_BODY, headers=ws.headers()),
        "form_drafts",
        "credits_exhausted",
    )


# ---------------------------------------------------------------- the member's credit status


async def test_status_shows_pauses_at_zero_from_policy(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await grant(ws, 100)
    for path in (f"{API}/billing/credits/status", f"{API}/billing/credits"):
        r = await client.get(path, headers=ws.headers())
        assert r.status_code == 200, r.text
        assert r.json()["pauses_at_zero"] is False, path  # default: AI carries on at 0
    await pause_mode(ws)
    for path in (f"{API}/billing/credits/status", f"{API}/billing/credits"):
        r = await client.get(path, headers=ws.headers())
        assert r.status_code == 200, r.text
        assert r.json()["pauses_at_zero"] is True, path


# ---------------------------------------------------------------- the runaway-cap alert


async def cap_mails(ws: Workspace) -> list[Any]:
    return [m for m in await support_mails(ws) if m[1].startswith("ai-credits-cap:")]


async def test_cap_alert_once_per_cycle(ws: Workspace) -> None:
    # Continue mode (default); cap = 1 x the 10 credits this cycle.
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(1))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 4, new_key(QUESTIONS), feature="purser")  # 8 of 10
    assert await cap_mails(ws) == []
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # 10: the cap
    [(payload, key, subject_type)] = await cap_mails(ws)
    first = await account(ws)
    assert first is not None
    assert key == cap_alert_key(first.id, first.cycle_started_at)
    assert subject_type == "ai_credit_account"
    assert payload["subject"].startswith("AI use reached the safety limit: ")
    for expected in (str(ws.tenant_id), "/ops/credits", "Safety limit: 10"):
        assert expected in payload["body_text"]
    assert "agent" not in payload["body_text"].lower()
    # A second trip in the same cycle queues nothing more.
    await record(ws, QUESTIONS, 2, new_key(QUESTIONS), feature="purser")
    assert len(await cap_mails(ws)) == 1
    # The next cycle: reached again, told again.
    await grant(ws, 10, new_cycle=True, at=clock.now())
    await record(ws, QUESTIONS, 5, new_key(QUESTIONS), feature="purser")
    mails = await cap_mails(ws)
    assert len(mails) == 2
    assert mails[0][1] != mails[1][1]
    # The cap alert goes to support only; members get no cap notice.
    assert {n.title for n in await notifications(ws)} <= {"AI credits: credits added"}


async def test_cap_alert_in_pause_mode(ws: Workspace) -> None:
    await set_policy(ws, at_zero="pause", monthly_grant=D(0), runaway_multiple=D(1))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 5, new_key(QUESTIONS), feature="purser")  # 0 left, at the cap
    assert len(await cap_mails(ws)) == 1
    # Pause mode sends no exhausted email to support (members are told instead).
    assert [m for m in await support_mails(ws) if m[1].startswith("ai-credits-exhausted:")] == []


async def test_no_cap_alert_below_the_cap(ws: Workspace) -> None:
    await use_up(ws)  # default policy: cap 5 x 1,500
    assert await cap_mails(ws) == []
