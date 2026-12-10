"""Low (20% left) and exhausted (0) notices (ADR 0702): each event once per cycle / once until
the balance goes above 0 again, told to the members who manage settings (kind `ai_allowance`,
deduplicated by key); a top-up tells them too."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import Meter
from app.core.constants import Role
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from tests.integration.ai_credits.support import (
    account,
    credit,
    credit_events,
    grant,
    notifications,
    sys_ctx,
)
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace

D = Decimal
RECORDS = Meter.AI_MANAGED_RECORDS  # 10 credits each
PAGES = Meter.DOCUMENT_PAGES_READ  # 1 credit each
DRAFTS = Meter.AI_DRAFTS  # 2 credits each


def _types(events: list[object]) -> list[str]:
    return [str(getattr(e, "type", "")) for e in events]


async def test_low_once_per_cycle(ws: Workspace) -> None:
    await ws.add_member(Role.ADMIN)
    cycle = datetime(2026, 12, 1, tzinfo=UTC)
    await grant(ws, 100, at=cycle)
    await record(ws, RECORDS, 7, new_key(RECORDS))  # 30 left: above the line
    assert "ai_credits.low" not in _types(await credit_events(ws))
    await record(ws, RECORDS, 1, new_key(RECORDS))  # 20 left: at the line
    await record(ws, PAGES, 1, new_key(PAGES))  # 19 left: already told
    lows = [e for e in await credit_events(ws) if e.type == "ai_credits.low"]
    assert len(lows) == 1
    armed_at = lows[0].payload.pop("armed_at")
    assert datetime.fromisoformat(armed_at).tzinfo is not None
    assert lows[0].payload == {
        "balance": "20",
        "cycle_credited": "100",
        "cycle_started_at": cycle.isoformat(),
        "percent_left": 20,
    }
    assert lows[0].subject_type == "ai_credit_account"
    assert lows[0].actor_type == "system"
    # #707: in the default mode members get no low notice (#709 turns it on for `pause`).
    assert await notifications(ws) == []
    # A new cycle re-arms the low notice.
    await grant(ws, 100, new_cycle=True, at=datetime(2027, 1, 1, tzinfo=UTC))  # 119 credited
    await record(ws, RECORDS, 10, new_key(RECORDS))  # 19 left
    lows = [e for e in await credit_events(ws) if e.type == "ai_credits.low"]
    assert len(lows) == 2
    assert await notifications(ws) == []


async def test_exhausted_once_and_rearmed_by_top_up(ws: Workspace) -> None:
    await grant(ws, 2)
    await record(ws, DRAFTS, 1, new_key(DRAFTS))  # 0 left
    await record(ws, DRAFTS, 1, new_key(DRAFTS))  # still 0: told already
    exhausted = [e for e in await credit_events(ws) if e.type == "ai_credits.exhausted"]
    assert len(exhausted) == 1
    assert exhausted[0].payload["balance"] == "0"
    assert exhausted[0].payload["cycle_credited"] == "2"
    assert exhausted[0].payload["unfunded"] == "0"
    # Straight to 0: the exhausted notice says it all, no low one.
    assert "ai_credits.low" not in _types(await credit_events(ws))
    row = await account(ws)
    assert row is not None
    assert row.exhausted_at is not None
    # #707: in the default mode members get no used-up notice (#709 turns it on for `pause`).
    assert await notifications(ws) == []

    await credit(ws, CreditEntryKind.TOP_UP, 10, reason="Asked for more")
    row = await account(ws)
    assert row is not None
    assert row.exhausted_at is None
    topped = [n for n in await notifications(ws) if n.title == "AI credits: credits added"]
    assert len(topped) == 1
    assert "10 AI credits were added. Balance: 10." in (topped[0].body or "")

    await record(ws, DRAFTS, 5, new_key(DRAFTS))  # 10 credits: 0 again
    exhausted = [e for e in await credit_events(ws) if e.type == "ai_credits.exhausted"]
    assert len(exhausted) == 2  # re-armed by the top-up
    assert exhausted[0].payload["armed_at"] != exhausted[1].payload["armed_at"]
    used_up = [n for n in await notifications(ws) if n.title == "AI credits: used up"]
    assert used_up == []  # #707: not told in the default mode

    # A repeated delivery of the same event notifies nobody twice (same key).
    ctx = sys_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        await EventRepository(s).append(
            ctx,
            type=exhausted[1].type,
            subject_type=exhausted[1].subject_type,
            subject_id=exhausted[1].subject_id,
            payload=dict(exhausted[1].payload),
        )
    assert len([e for e in await credit_events(ws) if e.type == "ai_credits.exhausted"]) == 3
    used_up = [n for n in await notifications(ws) if n.title == "AI credits: used up"]
    assert used_up == []


async def test_rule_targets_settings_managers(ws: Workspace) -> None:
    await ws.add_member(Role.ADMIN)
    await ws.add_member(Role.OPS)
    await ws.add_member(Role.FINANCE)
    await grant(ws, 1)
    await record(ws, PAGES, 1, new_key(PAGES))
    assert await notifications(ws) == []  # #707: used up tells no one in the default mode
    await credit(ws, CreditEntryKind.TOP_UP, 5, reason="Asked for more")
    notes = await notifications(ws)
    # Owner and admin manage settings; operations and finance do not.
    assert len(notes) == 2
    assert ws.owner_id in {n.recipient_id for n in notes}
    assert len({n.recipient_id for n in notes}) == 2
    assert all("agent" not in (n.title + (n.body or "")).lower() for n in notes)
    # A later debit sends none.
    await record(ws, PAGES, 1, new_key(PAGES))
    assert len(await notifications(ws)) == 2
