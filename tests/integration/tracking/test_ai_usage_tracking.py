"""The `tracked_containers` meter (ADR 0214): a container counts once per month when Live tracking
applies carrier data to it, however many updates arrive; with Live tracking off the events are
stored and shown and nothing is counted."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.core.ai_features import AIFeature
from app.core.ai_usage import Meter
from app.core.tracking_constants import LocationRole
from tests.ai_switches import turn_off
from tests.integration.ai_usage.support import events, set_zone, used
from tests.integration.conftest import Workspace
from tests.integration.tracking.support import (
    CONTAINER,
    activate,
    event,
    ingest,
    registry,
    seed_shipment,
    subscribe,
)

T = datetime(2027, 3, 3, 8, 0, tzinfo=UTC)
CONTAINERS = Meter.TRACKED_CONTAINERS
SECOND = "MSKU1234565"


async def test_a_container_counts_once_a_month(ws: Workspace) -> None:
    await set_zone(ws, "UTC")
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    report = await ingest(
        ws, sub.id, [event("GTIN", T + timedelta(hours=1))], at=T + timedelta(hours=2)
    )
    assert report.new_events == 1
    assert await used(ws, CONTAINERS) == 1
    await ingest(ws, sub.id, [event("LOAD", T + timedelta(days=1))], at=T + timedelta(days=1))
    assert await used(ws, CONTAINERS) == 1
    # A second container appears on the same shipment; then a new month starts.
    await ingest(
        ws,
        sub.id,
        [event("LOAD", T + timedelta(days=2), container=SECOND)],
        at=T + timedelta(days=2),
    )
    assert await used(ws, CONTAINERS) == 2
    april = datetime(2027, 4, 2, 8, 0, tzinfo=UTC)
    await ingest(ws, sub.id, [event("DEPA", april)], at=april)
    assert await used(ws, CONTAINERS) == 3
    rows = await events(ws, CONTAINERS)
    assert [e.period for e in rows] == [date(2027, 3, 1)] * 2 + [date(2027, 4, 1)]
    assert {e.subject_id for e in rows} == {s.id}
    assert all(e.feature == "live_tracking" for e in rows)
    # Container numbers never appear in the keys.
    assert all(CONTAINER not in e.idempotency_key and SECOND not in e.idempotency_key for e in rows)


async def test_a_delivery_with_nothing_new_counts_nothing(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    load = event("LOAD", T + timedelta(hours=1), role=LocationRole.ORIGIN)
    await ingest(ws, sub.id, [load], at=T + timedelta(hours=2))
    await ingest(ws, sub.id, [load], at=T + timedelta(hours=3))  # a replay
    assert await used(ws, CONTAINERS) == 1


async def test_live_tracking_off_stores_events_and_counts_nothing(ws: Workspace) -> None:
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.LIVE_TRACKING)
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    report = await ingest(
        ws, sub.id, [event("LOAD", T + timedelta(hours=1))], at=T + timedelta(hours=2)
    )
    assert report.new_events == 1
    assert await events(ws) == []
